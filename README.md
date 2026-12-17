# SERVERPULSE — Real-Time Server Monitoring System

**SERVERPULSE** is a full-stack, real-time web-based server monitoring application built with **Python (Flask)**, **psutil**, **SQLite**, **Chart.js**, **Docker**, and **Jenkins CI/CD**. It was designed as a complete, production-inspired mini-project for **B.E. Computer Science — Fundamentals of DevOps**.

---

## 1. Project Introduction

Modern software teams rely on continuous infrastructure observability to detect bottlenecks, prevent downtime, and plan resource capacity. **SERVERPULSE** provides a dark-themed DevOps monitoring dashboard that reads live operating system telemetry via `psutil`, stores historical metrics and alerts in SQLite, renders interactive real-time charts with Chart.js, and automates testing, containerization, and local deployment using Docker and Jenkins.

---

## 2. Problem Statement

Without a centralized monitoring interface:
- Administrators must manually run CLI utilities (`top`, `htop`, `df`, `free`, `Task Manager`) to inspect CPU, RAM, disk, and network usage.
- Threshold breaches go unnoticed until applications slow down or crash.
- Historical resource trends and past incidents are lost without persistent logging.
- Manual deployments lack automated testing and repeatable packaging.

---

## 3. Proposed Solution

**SERVERPULSE** solves these challenges by providing:
1. **Real-Time Web Telemetry:** Polls live OS metrics every 2 seconds (configurable) via Flask REST APIs with zero page reloads.
2. **Automatic Threshold Alerting:** Evaluates CPU, RAM, and Disk usage against configurable thresholds and logs deduplicated `Normal`, `Warning`, and `Critical` alerts.
3. **Persistent Storage:** Stores time-series monitoring snapshots, alerts, and user settings in SQLite (`monitoring.db`).
4. **Interactive Analytics:** Visualizes live and historical trends using Chart.js line and bar charts.
5. **DevOps Automation:** Includes automated unit/API tests, a `Dockerfile` for containerized execution, and a 5-stage `Jenkinsfile` CI/CD pipeline.

---

## 4. Technologies Used

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Backend** | Python 3, Flask | REST API endpoints & template serving |
| **System Telemetry** | `psutil` | Live CPU, RAM, Disk, Network, and Uptime metrics |
| **Database** | SQLite (`sqlite3`) | Metrics history, alerts, and persistent settings |
| **Frontend** | HTML5, CSS3, JavaScript (ES6) | Dark DevOps UI & async polling |
| **Visualization** | Chart.js 4 | Real-time & historical charts |
| **Testing** | Python `unittest` / `pytest` | Automated API, DB, and alert tests |
| **Containerization** | Docker, Gunicorn | Portable container packaging |
| **CI/CD** | Jenkins (`Jenkinsfile`) | Checkout, install, test, build, and local deploy |
| **Version Control** | Git & GitHub | Source code management |

---

## 5. Key Features

- **System Overview (`/`):** Live CPU, Memory, Disk, Network (upload/download speeds & totals), and Server Status/Uptime cards with green/yellow/red status indicators and live charts.
- **Server Health (`/health`):** Hostname, OS, architecture, Python version, CPU logical/physical cores, clock speed, RAM summary, boot time, uptime, and mounted disk partitions table.
- **Performance Analytics (`/analytics`):** Dedicated Chart.js visualizations for CPU %, Memory %, Disk %, and Network KB/s backed by SQLite history and live updates.
- **Alerts & Notifications (`/alerts`):** Automatic threshold alerts with state-transition deduplication (prevents alert spam), severity/date filtering, active alert badge in the sidebar, and one-click acknowledgement.
- **Monitoring History (`/history`):** Tabular CPU, RAM, Disk, Network, and Alert logs stored in SQLite with date filtering and a confirmation modal to clear history.
- **Settings (`/settings`):** Persistent configuration of CPU warning/critical thresholds, RAM warning threshold, Disk threshold, and polling/collection refresh interval.

### Default Alert Thresholds

| Metric | Warning Threshold | Critical Threshold |
| :--- | :--- | :--- |
| **CPU Usage** | > 80% | > 90% |
| **RAM Usage** | > 85% | — |
| **Disk Usage** | > 90% (Critical by default) | > 90% |

---

## 6. Project Structure

```text
server-monitoring-system/
├── app.py                  # Flask application factory, page routes & REST API
├── monitor.py              # psutil metric collector, alert evaluator & background worker
├── database.py             # Thread-safe SQLite database manager
├── requirements.txt        # Python dependencies
├── Dockerfile              # Container build definition
├── Jenkinsfile             # 5-stage Jenkins declarative CI/CD pipeline
├── README.md               # Project documentation
├── monitoring.db           # SQLite database (auto-created on startup)
├── templates/
│   ├── base.html           # Shared sidebar & topbar layout
│   ├── index.html          # Overview dashboard
│   ├── health.html         # Server Health & host specs
│   ├── analytics.html      # Performance Analytics charts
│   ├── alerts.html         # Alerts & Notifications
│   ├── history.html        # Monitoring History & date filter
│   └── settings.html       # Persistent threshold settings
├── static/
│   ├── css/style.css       # Dark DevOps theme styles
│   ├── js/dashboard.js     # Live polling, Chart.js & page controllers
│   └── images/logo.svg     # SERVERPULSE brand icon
└── tests/
    └── test_app.py         # Automated Flask, SQLite & alert tests
```

---

## 7. Installation & Running Locally (Windows / Linux / macOS)

### Prerequisites
- Python 3.10+
- Git

### Setup Steps

1. **Clone or navigate to the project directory:**
   ```bash
   cd server-monitoring-system
   ```

2. **Create and activate a virtual environment (recommended):**
   - **Windows (PowerShell):**
     ```powershell
     python -m venv .venv
     .\.venv\Scripts\Activate.ps1
     ```
   - **Linux / macOS:**
     ```bash
     python3 -m venv .venv
     source .venv/bin/activate
     ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Run the application:**
   ```bash
   python app.py
   ```

5. **Open the dashboard in your browser:**
   ```text
   http://127.0.0.1:5000
   ```

### Running Automated Tests

```bash
python -m unittest discover -s tests -v
```
Or with `pytest`:
```bash
pytest tests/test_app.py -v
```

---

## 8. Running with Docker

### Build the Docker Image
```bash
docker build -t serverpulse-monitor:latest .
```

### Run the Container
```bash
docker run -d --name serverpulse-app -p 5000:5000 serverpulse-monitor:latest
```

Then open `http://localhost:5000` in your browser.

### Important Note on Container vs. Host Monitoring
> **Container-Visible Metrics vs. Host-Level Monitoring:**
> When `SERVERPULSE` runs inside a standard Docker container, `psutil` reports **container-visible metrics** (for example, the container's cgroup memory/CPU limits, container virtual network interface `eth0`, container uptime, and container overlay filesystem).
>
> To monitor **host-level** system metrics from inside a Docker container, the container must be granted appropriate host namespace and filesystem access, such as:
> ```bash
> docker run -d --name serverpulse-host \
>   -p 5000:5000 \
>   --pid=host \
>   --net=host \
>   -v /:/hostfs:ro \
>   serverpulse-monitor:latest
> ```
> *(Use host-level flags only in trusted monitoring environments, as `--pid=host` and `--net=host` reduce container isolation.)*

---

## 9. Jenkins CI/CD Pipeline Explanation

The included `Jenkinsfile` implements a local 5-stage DevOps CI/CD pipeline:

1. **Checkout Source Code (`checkout scm`):** Pulls the latest code from Git/GitHub.
2. **Install Dependencies:** Sets up a Python virtual environment and installs packages from `requirements.txt`.
3. **Run Application Tests:** Executes `tests/test_app.py` to validate APIs, SQLite storage, alert deduplication, and page rendering before packaging.
4. **Build Docker Image:** Builds a versioned Docker image (`serverpulse-monitor:<BUILD_NUMBER>` and `:latest`).
5. **Deploy Application:** Replaces any existing `serverpulse-app` container locally, starts the updated container on port `5000`, and runs a health-check probe against `/api/health-check`.

---

## 10. REST API Endpoints

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/api/metrics` | `GET` | Returns real-time CPU, RAM, Disk, Network, and Uptime metrics |
| `/api/alerts` | `GET` | Returns recent alerts and severity summary counts |
| `/api/alerts/acknowledge` | `POST` | Acknowledges active alerts and updates badge count |
| `/api/history` | `GET` | Returns historical metrics and alerts (supports `?date=YYYY-MM-DD`) |
| `/api/history` | `DELETE` | Clears stored metrics and/or alert history (`scope`: `metrics`, `alerts`, `all`) |
| `/api/server-info` | `GET` | Returns hostname, OS, Python version, CPU cores, RAM, and disk partitions |
| `/api/settings` | `GET` | Returns current alert thresholds and refresh interval |
| `/api/settings` | `POST` | Validates and persists updated thresholds and refresh interval |
| `/api/health-check` | `GET` | Returns container/service health status (`{"status": "ok"}`) |

---

## 11. Screenshots

> Run the application locally (`python app.py`) and visit `http://127.0.0.1:5000` to capture live screenshots for your project report:

- **Overview Dashboard (`/`)** — Live CPU, RAM, Disk, Network, Server Status cards and streaming charts.
- **Server Health (`/health`)** — Host specifications and disk partition breakdown.
- **Performance Analytics (`/analytics`)** — Historical and real-time Chart.js visualizations.
- **Alerts & Notifications (`/alerts`)** — Threshold alerts with severity indicators and sidebar badge.
- **Monitoring History (`/history`)** — Date-filtered SQLite records and clear-history confirmation modal.
- **Settings (`/settings`)** — Configurable warning/critical thresholds and refresh interval.
