"""
QA Device Monitor — Web Dashboard
==================================
Each user gets their own session. Only one browser job runs at a time.

Run:  python server.py
Open: http://localhost:5100  (or http://<your-ip>:5100 from other devices)
"""

import json
import threading
import time
import re
import logging
import socket
from datetime import datetime, timedelta
from queue import Queue

from flask import Flask, render_template, request, jsonify, Response
import yaml

from monitor import (
    GPXDashboard, load_config, get_timeout_for_device, format_duration,
    should_ignore_device, get_qa_profile, NO_REPORT_VALUES, clean_last_report,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("qa_web")

app = Flask(__name__, static_folder="static", template_folder="templates")
config = load_config("config.yaml")


# ---------------------------------------------------------------------------
# Session State
# ---------------------------------------------------------------------------

class SessionState:
    def __init__(self, sid):
        self.sid = sid
        self.reset()
        self.event_subscribers = []

    def reset(self):
        self.running = False
        self.job_type = None
        self.stop_requested = False
        self.devices = {}
        self.log = []
        self.started_at = None
        self.completed = False
        self.summary = None

    def add_log(self, msg, level="info"):
        entry = {"time": datetime.now().strftime("%H:%M:%S"), "msg": msg, "level": level}
        self.log.append(entry)
        logger.info(f"[{self.sid[:6]}] {msg}")
        self.push_event("log", entry)

    def push_event(self, event_type, data):
        for q in list(self.event_subscribers):
            try:
                q.put_nowait({"type": event_type, "data": data})
            except:
                pass

    def get_status(self):
        devices_list = []
        for did, dev in self.devices.items():
            d = {
                "serial": did,
                "device_type": dev.get("device_type", ""),
                "status": dev.get("status", "pending"),
                "last_report": dev.get("last_report", ""),
                "last_location": dev.get("last_location", ""),
                "elapsed": "",
                "reports": dev.get("report_count", 0),
                "required": dev.get("required_reports", 1),
                "fail_reason": dev.get("fail_reason", ""),
            }
            if dev.get("start_time"):
                d["elapsed"] = format_duration((datetime.now() - dev["start_time"]).total_seconds())
            devices_list.append(d)

        passed = sum(1 for d in devices_list if d["status"] == "passed")
        failed = sum(1 for d in devices_list if d["status"] == "failed")
        pending = sum(1 for d in devices_list if d["status"] == "pending")

        return {
            "running": self.running, "job_type": self.job_type,
            "completed": self.completed, "stop_requested": self.stop_requested,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "elapsed": format_duration((datetime.now() - self.started_at).total_seconds()) if self.started_at else "",
            "devices": devices_list,
            "passed": passed, "failed": failed, "pending": pending,
            "total": len(devices_list), "summary": self.summary, "log": self.log[-50:],
        }


sessions = {}
sessions_lock = threading.Lock()


def get_session(sid):
    if not sid:
        return None
    with sessions_lock:
        if sid not in sessions:
            sessions[sid] = SessionState(sid)
        return sessions[sid]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def parse_device_ids(text):
    ids = set()
    for match in re.finditer(r"(\d+)\s*-\s*(\d+)", text):
        s, e = int(match.group(1)), int(match.group(2))
        if s > e: s, e = e, s
        if e - s > 500: e = s + 500
        for i in range(s, e + 1):
            ids.add(str(i))
    remaining = re.sub(r"(\d+)\s*-\s*(\d+)", "", text)
    for match in re.finditer(r"\b(\d{5,7})\b", remaining):
        ids.add(match.group(1))
    return sorted(ids, key=lambda x: int(x))


def parse_report_timestamp(ts_str):
    if not ts_str:
        return None
    ts = re.sub(r'\s+', ' ', ts_str.strip())
    ts = re.sub(r'(\d+)(st|nd|rd|th)', r'\1', ts)
    for fmt in ["%b %d, %Y %I:%M %p", "%b %d, %Y %I:%M:%S %p", "%b %d, %Y %H:%M"]:
        try:
            return datetime.strptime(ts, fmt)
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Job: Check
# ---------------------------------------------------------------------------

def job_check(device_ids, st):
    st.running = True
    st.job_type = "check"
    st.completed = False
    st.started_at = datetime.now()


    try:
        dash = GPXDashboard(config)
        dash.start()
        st.add_log(f"Checking {len(device_ids)} device(s)...")

        today_str = None
        try:
            today_str = datetime.now().strftime("%b %-d, %Y")
        except ValueError:
            today_str = datetime.now().strftime("%b %#d, %Y")

        for i, did in enumerate(device_ids):
            if st.stop_requested: break
            st.add_log(f"Looking up {did} ({i+1}/{len(device_ids)})...")
            result = dash.lookup_device(did)

            dev = {"serial": did, "device_type": result.get("device_type", ""),
                   "status": "pending", "last_report": "", "last_location": "",
                   "start_time": datetime.now(), "report_count": 0, "required_reports": 1, "fail_reason": ""}

            if not result.get("found"):
                dev["status"] = "failed"
                dev["fail_reason"] = result.get("error", "Not found")
            elif not result.get("has_report"):
                dev["status"] = "failed"
                dev["fail_reason"] = "No report"
            else:
                ts = result.get("last_reported_at", "")
                dev["last_report"] = ts
                dev["last_location"] = result.get("last_location", "")
                if today_str and today_str in ts:
                    dev["status"] = "passed"
                    dev["report_count"] = 1
                else:
                    dev["status"] = "warning"
                    dev["report_count"] = 1
                    dev["fail_reason"] = "Last report not from today"

            st.devices[did] = dev
            st.push_event("device_update", dev)
            st.add_log(f"  {did}: {dev['status']} — {dev.get('last_report') or dev.get('fail_reason', '')}")

        dash.stop()
        passed = sum(1 for d in st.devices.values() if d["status"] == "passed")
        st.summary = {"passed": passed, "total": len(device_ids),
                       "elapsed": format_duration((datetime.now() - st.started_at).total_seconds())}
        st.add_log(f"Check complete: {passed}/{len(device_ids)} reported today")

    except Exception as e:
        st.add_log(f"Error: {str(e)}", "error")
    finally:
        st.push_event("job_complete", st.summary)


# ---------------------------------------------------------------------------
# Job: Run (auto-detect)
# ---------------------------------------------------------------------------

def job_run(st, device_ids=None):
    st.running = True
    st.job_type = "run"
    st.completed = False
    st.started_at = datetime.now()


    try:
        dash = GPXDashboard(config)
        dash.start()
        dash.go_to_inventory_devices()

        if device_ids:
            st.add_log(f"Scanning for {len(device_ids)} specific device(s)...")
            table_data = dash.scan_inventory_table(target_ids=device_ids)
            pending_ids = device_ids
        else:
            st.add_log("Auto-detecting unreported Inventory devices...")
            table_data = dash.scan_inventory_table()
            pending_ids = [did for did, d in table_data.items()
                           if not d["has_report"] and not should_ignore_device(d["device_type"], config)]

        if not pending_ids:
            st.add_log("No unreported devices found.")
            dash.stop()
            st.completed = True
            st.running = False
            return

        st.add_log(f"Monitoring {len(pending_ids)} device(s)...")
        pending = {}
        for did in pending_ids:
            d = table_data.get(did, {})
            dtype = d.get("device_type", "Unknown")
            dev = {"serial": did, "device_type": dtype, "status": "pending",
                   "last_report": "", "last_location": "", "start_time": datetime.now(),
                   "timeout": get_timeout_for_device(dtype, config),
                   "report_count": 0, "required_reports": 1, "fail_reason": ""}
            st.devices[did] = dev
            pending[did] = dev
            st.push_event("device_update", dev)

        poll_interval = config.get("poll_interval_seconds", 30)
        while pending and not st.stop_requested:
            st.add_log(f"Polling {len(pending)} pending device(s)...")
            dash.go_to_first_page()
            table_data = dash.scan_inventory_table(target_ids=list(pending.keys()))
            now = datetime.now()

            for did in list(pending.keys()):
                if st.stop_requested: break
                dev = pending[did]
                data = table_data.get(did)
                if data and data.get("has_report"):
                    dev["status"] = "passed"
                    dev["last_report"] = data.get("last_report", "")
                    dev["report_count"] = 1
                    st.add_log(f"  {did}: Reporting ({format_duration((now - dev['start_time']).total_seconds())})")
                    del pending[did]
                    st.push_event("device_update", dev)
                elif now - dev["start_time"] > timedelta(minutes=dev["timeout"]):
                    dev["status"] = "failed"
                    dev["fail_reason"] = f"Timeout ({dev['timeout']}min)"
                    st.add_log(f"  {did}: TIMEOUT", "error")
                    del pending[did]
                    st.push_event("device_update", dev)

            if pending and not st.stop_requested:
                time.sleep(poll_interval)

        dash.stop()
        passed = sum(1 for d in st.devices.values() if d["status"] == "passed")
        failed = sum(1 for d in st.devices.values() if d["status"] == "failed")
        st.summary = {"passed": passed, "failed": failed, "total": len(st.devices),
                       "elapsed": format_duration((datetime.now() - st.started_at).total_seconds())}
        st.add_log(f"Run complete: {passed} passed, {failed} failed")

    except Exception as e:
        st.add_log(f"Error: {str(e)}", "error")
    finally:
        st.push_event("job_complete", st.summary)


# ---------------------------------------------------------------------------
# Job: QA Validation
# ---------------------------------------------------------------------------

def job_qa(device_ids, st):
    st.running = True
    st.job_type = "qa"
    st.completed = False
    st.started_at = datetime.now()


    try:
        dash = GPXDashboard(config)
        dash.start()
        st.add_log(f"QA validation for {len(device_ids)} device(s)...")

        for i, did in enumerate(device_ids):
            if st.stop_requested: break
            st.add_log(f"Looking up {did} ({i+1}/{len(device_ids)})...")
            result = dash.lookup_device(did)

            if not result.get("found"):
                st.devices[did] = {"serial": did, "device_type": "", "status": "failed",
                    "fail_reason": result.get("error", "Not found"), "last_report": "", "last_location": "",
                    "start_time": datetime.now(), "report_count": 0, "required_reports": 1}
                st.push_event("device_update", st.devices[did])
                continue

            device_type = result.get("device_type", "")
            profile = get_qa_profile(device_type, config)
            if not profile:
                st.devices[did] = {"serial": did, "device_type": device_type, "status": "failed",
                    "fail_reason": f"No QA profile for {device_type}", "last_report": "", "last_location": "",
                    "start_time": datetime.now(), "report_count": 0, "required_reports": 1}
                st.push_event("device_update", st.devices[did])
                continue

            initial_ts = parse_report_timestamp(result.get("last_reported_at"))
            reports = []
            if result.get("has_report") and initial_ts:
                reports.append(initial_ts)

            dev = {
                "serial": did, "device_type": device_type,
                "device_url": result.get("device_url"), "profile_name": profile["name"],
                "status": "pending", "last_report": result.get("last_reported_at", ""),
                "last_location": result.get("last_location", ""),
                "start_time": datetime.now(), "report_count": len(reports),
                "required_reports": profile["required_reports"],
                "interval_minutes": profile.get("interval_minutes", 0),
                "tolerance_minutes": profile.get("tolerance_minutes", 0),
                "reports": reports, "last_seen_ts": result.get("last_reported_at"),
                "timeout": profile["timeout_minutes"],
                "poll_minutes": profile.get("poll_minutes", 3), "fail_reason": "",
            }
            st.devices[did] = dev
            st.push_event("device_update", dev)

            if len(reports) >= profile["required_reports"]:
                dev["status"] = "passed"
                st.add_log(f"  {did}: Already has {len(reports)}/{profile['required_reports']} report(s) — PASSED")
                st.push_event("device_update", dev)

        # Poll loop
        pending = {did: d for did, d in st.devices.items() if d["status"] == "pending"}
        if pending:
            poll_seconds = max(30, min(d.get("poll_minutes", 3) for d in pending.values()) * 60)
            st.add_log(f"Polling {len(pending)} device(s)...")

            while pending and not st.stop_requested:
                for did in list(pending.keys()):
                    if st.stop_requested: break
                    dev = pending[did]

                    elapsed_min = (datetime.now() - dev["start_time"]).total_seconds() / 60
                    if elapsed_min > dev["timeout"]:
                        dev["status"] = "failed"
                        dev["fail_reason"] = f"Timeout ({dev['timeout']}min) — got {dev['report_count']}/{dev['required_reports']} reports"
                        st.add_log(f"  {did}: TIMEOUT — {dev['fail_reason']}", "error")
                        del pending[did]
                        st.push_event("device_update", dev)
                        continue

                    result = dash.read_device_by_url(dev["device_url"], did) if dev.get("device_url") else dash.lookup_device(did)
                    if not result.get("found"):
                        continue

                    current_ts_str = result.get("last_reported_at")
                    current_ts = parse_report_timestamp(current_ts_str)

                    if current_ts and current_ts_str != dev["last_seen_ts"]:
                        dev["last_seen_ts"] = current_ts_str
                        dev["last_report"] = current_ts_str
                        dev["last_location"] = result.get("last_location", "")

                        if not dev["reports"] or current_ts != dev["reports"][-1]:
                            # Enforce minimum interval between counted reports
                            min_interval = dev.get("interval_minutes", 0) - dev.get("tolerance_minutes", 0)
                            if min_interval > 0 and dev["reports"]:
                                gap = (current_ts - dev["reports"][-1]).total_seconds() / 60
                                if gap < min_interval:
                                    st.add_log(f"  {did}: Report seen but only {gap:.0f}min since last (need {min_interval:.0f}min) — waiting")
                                    st.push_event("device_update", dev)
                                    continue

                            dev["reports"].append(current_ts)
                            dev["report_count"] = len(dev["reports"])
                            st.add_log(f"  {did}: Report {dev['report_count']}/{dev['required_reports']}")
                            st.push_event("device_update", dev)

                            if dev["report_count"] >= dev["required_reports"]:
                                dev["status"] = "passed"
                                st.add_log(f"  {did}: PASSED — {dev['report_count']}/{dev['required_reports']} reports")
                                del pending[did]
                                st.push_event("device_update", dev)

                    elif not dev["reports"] and result.get("has_report") and current_ts:
                        dev["reports"].append(current_ts)
                        dev["report_count"] = 1
                        dev["last_seen_ts"] = current_ts_str
                        dev["last_report"] = current_ts_str
                        st.push_event("device_update", dev)

                pending = {did: d for did, d in st.devices.items() if d["status"] == "pending"}
                if pending and not st.stop_requested:
                    st.add_log(f"Next poll in {poll_seconds}s... ({len(pending)} pending)")
                    time.sleep(poll_seconds)

        dash.stop()
        passed = sum(1 for d in st.devices.values() if d["status"] == "passed")
        failed = sum(1 for d in st.devices.values() if d["status"] == "failed")
        st.summary = {"passed": passed, "failed": failed, "total": len(st.devices),
                       "elapsed": format_duration((datetime.now() - st.started_at).total_seconds())}
        st.add_log(f"QA complete: {passed} passed, {failed} failed")

    except Exception as e:
        st.add_log(f"Error: {str(e)}", "error")
    finally:
        st.push_event("job_complete", st.summary)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/status")
def api_status():
    st = get_session(request.args.get("sid", ""))
    if not st:
        return jsonify({"running": False, "completed": False, "devices": [], "log": [],
                        "passed": 0, "failed": 0, "pending": 0, "total": 0,
                        "summary": None, "elapsed": "", "job_type": None,
                        "stop_requested": False, "started_at": None})
    return jsonify(st.get_status())

@app.route("/api/check", methods=["POST"])
def api_check():
    data = request.json or {}
    st = get_session(data.get("sid", ""))
    if not st: return jsonify({"error": "No session"}), 400
    if st.running: return jsonify({"error": "You already have a job running"}), 409
    ids = parse_device_ids(data.get("serials", ""))
    if not ids: return jsonify({"error": "No valid device IDs"}), 400
    st.reset()
    threading.Thread(target=job_check, args=(ids, st), daemon=True).start()
    return jsonify({"ok": True, "count": len(ids)})

@app.route("/api/run", methods=["POST"])
def api_run():
    data = request.json or {}
    st = get_session(data.get("sid", ""))
    if not st: return jsonify({"error": "No session"}), 400
    if st.running: return jsonify({"error": "You already have a job running"}), 409
    serials = data.get("serials", "")
    ids = parse_device_ids(serials) if serials.strip() else None
    st.reset()
    threading.Thread(target=job_run, args=(st, ids), daemon=True).start()
    return jsonify({"ok": True, "mode": "specific" if ids else "auto"})

@app.route("/api/qa", methods=["POST"])
def api_qa():
    data = request.json or {}
    st = get_session(data.get("sid", ""))
    if not st: return jsonify({"error": "No session"}), 400
    if st.running: return jsonify({"error": "You already have a job running"}), 409
    ids = parse_device_ids(data.get("serials", ""))
    if not ids: return jsonify({"error": "No valid device IDs"}), 400
    st.reset()
    threading.Thread(target=job_qa, args=(ids, st), daemon=True).start()
    return jsonify({"ok": True, "count": len(ids)})

@app.route("/api/stop", methods=["POST"])
def api_stop():
    data = request.json or {}
    st = get_session(data.get("sid", ""))
    if not st or not st.running: return jsonify({"error": "No job running"}), 400
    st.stop_requested = True
    st.add_log("Stop requested...")
    return jsonify({"ok": True})

@app.route("/api/events")
def api_events():
    st = get_session(request.args.get("sid", ""))
    def stream():
        q = Queue()
        if st: st.event_subscribers.append(q)
        try:
            yield "data: {\"type\": \"connected\"}\n\n"
            while True:
                try:
                    event = q.get(timeout=30)
                    yield f"data: {json.dumps(event)}\n\n"
                except:
                    yield ": keepalive\n\n"
        finally:
            if st:
                try: st.event_subscribers.remove(q)
                except: pass
    return Response(stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except:
        return "localhost"

if __name__ == "__main__":
    ip = get_local_ip()
    port = 5100
    print(f"\n{'='*50}")
    print(f"  QA Device Monitor Dashboard")
    print(f"{'='*50}")
    print(f"  Local:   http://localhost:{port}")
    print(f"  Network: http://{ip}:{port}")
    print(f"{'='*50}\n")
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
