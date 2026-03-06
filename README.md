# QA Device Monitor

A Flask-powered dashboard that automates the QA process for GPX-managed IoT devices. Built for fulfillment teams that need to verify newly provisioned devices are reporting correctly before shipping.

Runs locally on a Windows PC and serves a responsive dashboard accessible from any browser on the same network — desktops, laptops, tablets, and phones.

![Python](https://img.shields.io/badge/Python-3.10+-blue)
![Flask](https://img.shields.io/badge/Flask-3.0+-green)
![Playwright](https://img.shields.io/badge/Playwright-automation-orange)

---

## Features

### Auto-Detect
Scans the GPX admin dashboard for unreported Inventory devices and monitors them in real time until they report in. Automatically identifies device types and applies the appropriate timeout (fast devices get 20 minutes, slow devices like Road Wired get 150 minutes). Smart Labels and other non-QA devices are filtered out automatically.

### Check
One-time lookup on a serial number or range. Searches each device on the GPX dashboard, pulls the Last Location Reported and timestamp from the detail page, and reports which devices have reported today vs. which haven't.

### QA Validation
Full device-type-aware testing that verifies devices send the correct number of reports at the expected intervals based on configurable QA profiles:

| Profile | Devices | Requirement |
|---|---|---|
| 3 Reports 15min Apart | AssetTrack Voyager, MicroTrack, Mobile 200 | 3 reports ~15 minutes apart |
| 3 Reports 1hr Apart | Protect Plus | 3 reports ~1 hour apart |
| 3 Reports 1 Day Apart | AssetTrack Charge, AssetTrack Mini, AssetTrack | 3 reports ~24 hours apart |
| 1 Report | Road Wired, AssetTrack Wired, Eco1 | 1 report |

The bot enforces minimum intervals between counted reports — if a device reports twice within minutes, only the first counts. It waits for the next report that meets the interval requirement.

### Additional Highlights
- **Per-user sessions** — Multiple team members can run jobs simultaneously, each with their own view
- **Real-time updates** — Live progress via Server-Sent Events with no page refresh
- **Network accessible** — Any device on the same Wi-Fi/network can access the dashboard
- **Configurable** — Device types, timeouts, polling intervals, QA profiles, and ignore lists are all defined in a simple YAML config
- **Responsive UI** — Works on desktop and mobile browsers

---

## Project Structure

```
device-qa-monitor/
├── server.py              # Flask web server and job logic
├── monitor.py             # Playwright automation for GPX dashboard
├── config.yaml            # Your configuration (do not commit)
├── config.example.yaml    # Configuration template
├── requirements.txt       # Python dependencies
└── templates/
    └── index.html         # Dashboard UI
```

---

## Prerequisites

- **Python 3.10+** — [python.org](https://www.python.org/downloads/) or install via [uv](https://github.com/astral-sh/uv)
- **GPX Admin Account** — Login credentials for admin.gpx.co
- **Windows 10/11** — Tested on Windows; should work on macOS/Linux with minor adjustments

---

## Installation

### 1. Clone the Repository

```bash
git clone https://github.com/your-username/device-qa-monitor.git
cd device-qa-monitor
```

### 2. Create a Virtual Environment

```bash
uv venv
.venv\Scripts\activate
```

Or with standard Python:

```bash
python -m venv .venv
.venv\Scripts\activate
```

### 3. Install Dependencies

```bash
uv pip install playwright pyyaml requests flask
playwright install chromium
```

Or with pip:

```bash
pip install -r requirements.txt
playwright install chromium
```

### 4. Configure

Copy the example config and fill in your credentials:

```bash
cp config.example.yaml config.yaml
```

Edit `config.yaml`:

```yaml
gpx_username: "your.email@company.com"
gpx_password: "your_password_here"
```

### 5. Allow Network Access (Optional)

If you want other devices on your network to access the dashboard, run this once in PowerShell as Administrator:

```powershell
netsh advfirewall firewall add rule name="QA Monitor" dir=in action=allow protocol=TCP localport=5100
```

---

## Usage

### Start the Server

```bash
.venv\Scripts\activate
python server.py
```

You'll see:

```
==================================================
  QA Device Monitor Dashboard
==================================================
  Local:   http://localhost:5100
  Network: http://192.168.1.105:5100
==================================================
```

- Open `http://localhost:5100` on the host PC
- Open `http://192.168.x.x:5100` from any other device on the network

### Dashboard Actions

**Auto-Detect** — Click "Scan & Monitor" to automatically find unreported Inventory devices and watch them until they report in.

**Check Devices** — Enter a serial number or range (e.g., `275302-275310`) and click "Check" for a one-time status report.

**QA Validation** — Enter a serial range (e.g., `274713-274715`) and click "Start QA" to run the full multi-report validation against the device's QA profile.

### Input Formats

The serial input accepts flexible formats:

```
275302-275310          # Range of 9 devices
275302 - 275310        # Spaces around dash are fine
274722 274721          # Individual serials
275302-275310 274722   # Mix of range and individual
```

---

## Configuration

All settings are in `config.yaml`. Here's a breakdown:

### GPX Credentials

```yaml
gpx_base_url: "https://admin.gpx.co"
gpx_username: "your.email@company.com"
gpx_password: "your_password_here"
```

### Polling and Timeouts

```yaml
poll_interval_seconds: 30          # How often to check during auto-detect/run
default_timeout_minutes: 20        # Timeout for fast devices
slow_device_timeout_minutes: 150   # Timeout for slow devices (Road Wired, etc.)
```

### Slow Devices

Devices matching these keywords get the longer timeout:

```yaml
slow_device_keywords:
  - "road wired"
  - "assettrack wired"
  - "protect plus"
```

### Ignored Devices

These device types are skipped during auto-detect:

```yaml
ignore_device_keywords:
  - "smart label"
```

### QA Profiles

Each profile defines the reporting requirements for a device type:

```yaml
qa_profiles:
  - name: "3 Reports 15min Apart"
    required_reports: 3        # How many reports needed to pass
    interval_minutes: 15       # Expected time between reports
    tolerance_minutes: 5       # Acceptable deviation from interval
    timeout_minutes: 75        # Max time before failing
    poll_minutes: 3            # How often to check the device
    device_types:
      - "assettrack voyager"
      - "microtrack"
      - "mobile 200"
```

- **`required_reports`** — Number of distinct reports needed to pass QA
- **`interval_minutes`** — Expected gap between reports; a new report only counts if at least `interval - tolerance` minutes have passed since the last counted report
- **`tolerance_minutes`** — Allowed deviation from the expected interval
- **`timeout_minutes`** — If the device hasn't passed QA within this time, it fails
- **`poll_minutes`** — How frequently the dashboard checks the device for new reports (set lower for testing, higher for production)

---

## How It Works

### Architecture

The application has three layers:

1. **`server.py`** — Flask web server that handles API requests, manages user sessions, and coordinates background jobs
2. **`monitor.py`** — Playwright browser automation that logs into GPX, navigates the admin dashboard, reads device tables, and searches for individual devices
3. **`templates/index.html`** — Responsive single-page dashboard with real-time updates via Server-Sent Events

### GPX Interaction

The tool uses Playwright to control a headless Chromium browser that:

1. Logs into admin.gpx.co with your credentials
2. Navigates to the Devices page and applies status filters
3. Reads the device table (for auto-detect and run jobs)
4. Uses the global search bar to look up individual devices by serial number (for check and QA jobs)
5. Reads the device detail page to get Last Location Reported, timestamp, and device type

### Session Isolation

Each browser tab generates a unique session ID. All API calls include this ID, so multiple users can run jobs simultaneously without seeing each other's results. Each job launches its own Playwright browser instance.

---

## Troubleshooting

### "Could not click search result"
The GPX search returns multiple results. The tool matches on `Serial: XXXXX` (not `ID: XXXXX`). If a device can't be found, verify the serial number exists in GPX.

### Browser window flashes on screen
Set `headless: true` in `config.yaml` to run the browser in the background.

### Can't access from other devices
Make sure the Windows Firewall rule is in place and you're using the Network URL (not `localhost`).

### Server crashes or stops responding
Restart with `python server.py`. Each job runs in its own thread, so a crash in one job won't affect others.

---

## Tech Stack

- **[Flask](https://flask.palletsprojects.com/)** — Lightweight web framework
- **[Playwright](https://playwright.dev/python/)** — Browser automation
- **[Server-Sent Events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events)** — Real-time push updates
- **Vanilla JavaScript** — No frontend framework needed
- **[PyYAML](https://pyyaml.org/)** — Configuration file parsing

---

## License

MIT
