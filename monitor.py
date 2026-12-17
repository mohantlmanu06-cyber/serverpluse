"""System monitoring engine built on psutil with threshold alert evaluation."""

from __future__ import annotations

import base64
import os
import platform
import shutil
import smtplib
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from email.message import EmailMessage
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import psutil

from database import MonitoringDatabase

BYTES_PER_KB = 1024.0
BYTES_PER_MB = 1024.0 ** 2
BYTES_PER_GB = 1024.0 ** 3


def format_uptime(seconds: float) -> str:
    """Format elapsed seconds into a human-readable uptime string."""
    total_seconds = max(0, int(seconds))
    days, remainder = divmod(total_seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours or days:
        parts.append(f"{hours}h")
    if minutes or hours or days:
        parts.append(f"{minutes}m")
    parts.append(f"{secs}s")
    return " ".join(parts)


class SystemMonitor:
    """Collects live OS metrics via psutil, records history, and generates alerts."""

    def __init__(self, db: MonitoringDatabase) -> None:
        self.db = db
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None

        # Prime psutil CPU measurement so the first read is meaningful
        try:
            psutil.cpu_percent(interval=None)
        except Exception:
            pass

        self._prev_net = self._safe_net_io()
        self._prev_net_time = time.monotonic()

        # Track active alert state per metric to avoid duplicate consecutive alerts
        self._active_states: dict[str, str] = {
            "cpu": self._load_initial_state("cpu"),
            "ram": self._load_initial_state("ram"),
            "disk": self._load_initial_state("disk"),
        }
        self._last_email_sent_at: dict[tuple[str, str], float] = {}
        self._latest_metrics: dict[str, Any] | None = None

    def _load_initial_state(self, metric_type: str) -> str:
        latest = self.db.get_latest_alert_for_metric(metric_type)
        if latest and latest.get("severity") in ("Normal", "Warning", "Critical"):
            return str(latest["severity"])
        return "Normal"

    @staticmethod
    def _safe_net_io():
        try:
            return psutil.net_io_counters()
        except Exception:
            return None

    @staticmethod
    def _get_primary_disk_path() -> str:
        """Select root filesystem path cleanly across Windows and POSIX/Docker."""
        if os.name == "nt":
            system_drive = os.environ.get("SystemDrive", "C:")
            return f"{system_drive}\\"
        return "/"

    def collect_metrics(self, persist: bool = False) -> dict[str, Any]:
        """Collect real-time CPU, RAM, Disk, Network, and Uptime metrics via psutil."""
        now_dt = datetime.now()
        timestamp_str = now_dt.strftime("%Y-%m-%d %H:%M:%S")
        settings = self.db.get_settings()

        # 1. CPU (measure over a brief 0.1s window so concurrent threads never read 0.0)
        try:
            cpu_per_core = [
                round(float(v), 1)
                for v in psutil.cpu_percent(interval=0.1, percpu=True)
            ]
            if cpu_per_core:
                cpu_percent = round(sum(cpu_per_core) / len(cpu_per_core), 1)
            else:
                cpu_percent = round(float(psutil.cpu_percent(interval=0.1)), 1)
        except Exception:
            cpu_percent = 0.0
            cpu_per_core = []

        # 2. Memory
        try:
            vm = psutil.virtual_memory()
            ram_total_gb = round(vm.total / BYTES_PER_GB, 2)
            ram_used_gb = round(vm.used / BYTES_PER_GB, 2)
            ram_avail_gb = round(vm.available / BYTES_PER_GB, 2)
            ram_percent = round(float(vm.percent), 1)
        except Exception:
            ram_total_gb = ram_used_gb = ram_avail_gb = ram_percent = 0.0

        # 3. Disk
        disk_path = self._get_primary_disk_path()
        try:
            disk = psutil.disk_usage(disk_path)
            disk_total_gb = round(disk.total / BYTES_PER_GB, 2)
            disk_used_gb = round(disk.used / BYTES_PER_GB, 2)
            disk_free_gb = round(disk.free / BYTES_PER_GB, 2)
            disk_percent = round(float(disk.percent), 1)
        except Exception:
            disk_total_gb = disk_used_gb = disk_free_gb = disk_percent = 0.0

        # 4. Network activity (delta rates + cumulative totals)
        with self._lock:
            current_net = self._safe_net_io()
            current_time = time.monotonic()
            elapsed = max(0.2, current_time - self._prev_net_time)

            if current_net is not None:
                if self._prev_net is not None:
                    bytes_sent_delta = max(0, current_net.bytes_sent - self._prev_net.bytes_sent)
                    bytes_recv_delta = max(0, current_net.bytes_recv - self._prev_net.bytes_recv)
                else:
                    bytes_sent_delta = 0
                    bytes_recv_delta = 0

                upload_kbps = round((bytes_sent_delta / elapsed) / BYTES_PER_KB, 2)
                download_kbps = round((bytes_recv_delta / elapsed) / BYTES_PER_KB, 2)
                sent_mb = round(current_net.bytes_sent / BYTES_PER_MB, 2)
                recv_mb = round(current_net.bytes_recv / BYTES_PER_MB, 2)

                self._prev_net = current_net
                self._prev_net_time = current_time
                net_available = True
            else:
                upload_kbps = download_kbps = sent_mb = recv_mb = 0.0
                net_available = False

        # 5. Uptime & Status
        try:
            boot_time = psutil.boot_time()
            uptime_seconds = max(0.0, time.time() - boot_time)
            uptime_formatted = format_uptime(uptime_seconds)
            boot_time_str = datetime.fromtimestamp(boot_time).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            uptime_seconds = 0.0
            uptime_formatted = "Unavailable"
            boot_time_str = "Unavailable"

        # Determine statuses against configured thresholds
        cpu_warn = float(settings["cpu_warning_threshold"])
        cpu_crit = float(settings.get("cpu_critical_threshold", 90.0))
        ram_warn = float(settings["ram_warning_threshold"])
        disk_warn = float(settings["disk_warning_threshold"])

        cpu_status = (
            "Critical" if cpu_percent > cpu_crit
            else "Warning" if cpu_percent > cpu_warn
            else "Normal"
        )
        ram_status = "Warning" if ram_percent > ram_warn else "Normal"
        if disk_percent > disk_warn:
            disk_status = "Critical" if (disk_warn >= 90.0 or disk_percent >= 90.0) else "Warning"
        else:
            disk_status = "Normal"

        metrics: dict[str, Any] = {
            "timestamp": timestamp_str,
            "status": "Running",
            "uptime_seconds": int(uptime_seconds),
            "uptime": uptime_formatted,
            "boot_time": boot_time_str,
            "cpu": {
                "percent": cpu_percent,
                "per_core": cpu_per_core,
                "cores_logical": psutil.cpu_count(logical=True) or 0,
                "cores_physical": psutil.cpu_count(logical=False) or psutil.cpu_count(logical=True) or 0,
                "status": cpu_status,
            },
            "memory": {
                "total_gb": ram_total_gb,
                "used_gb": ram_used_gb,
                "available_gb": ram_avail_gb,
                "percent": ram_percent,
                "status": ram_status,
            },
            "disk": {
                "mount": disk_path,
                "total_gb": disk_total_gb,
                "used_gb": disk_used_gb,
                "free_gb": disk_free_gb,
                "percent": disk_percent,
                "status": disk_status,
            },
            "network": {
                "available": net_available,
                "upload_kbps": upload_kbps,
                "download_kbps": download_kbps,
                "sent_mb": sent_mb,
                "recv_mb": recv_mb,
            },
            "thresholds": settings,
            "active_alerts": self.db.get_active_alert_count(),
            "latest_alert": self.db.get_latest_alert(),
        }

        if persist:
            self.db.record_metrics(metrics)
            self.evaluate_alerts(metrics, settings)
            metrics["active_alerts"] = self.db.get_active_alert_count()
            metrics["latest_alert"] = self.db.get_latest_alert()

        with self._lock:
            self._latest_metrics = metrics
        return metrics

    def evaluate_alerts(
        self,
        metrics: dict[str, Any],
        settings: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Evaluate thresholds and emit alerts only on state transitions."""
        cfg = settings or self.db.get_settings()
        ts = metrics.get("timestamp") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        generated: list[dict[str, Any]] = []

        cpu_val = float(metrics["cpu"]["percent"])
        ram_val = float(metrics["memory"]["percent"])
        disk_val = float(metrics["disk"]["percent"])

        cpu_warn = float(cfg["cpu_warning_threshold"])
        cpu_crit = float(cfg.get("cpu_critical_threshold", 90.0))
        ram_warn = float(cfg["ram_warning_threshold"])
        disk_warn = float(cfg["disk_warning_threshold"])

        if cpu_val > cpu_crit:
            cpu_sev, cpu_thresh = "Critical", cpu_crit
        elif cpu_val > cpu_warn:
            cpu_sev, cpu_thresh = "Warning", cpu_warn
        else:
            cpu_sev, cpu_thresh = "Normal", cpu_warn

        ram_sev = "Warning" if ram_val > ram_warn else "Normal"
        if disk_val > disk_warn:
            disk_sev = "Critical" if (disk_warn >= 90.0 or disk_val >= 90.0) else "Warning"
        else:
            disk_sev = "Normal"

        checks = [
            (
                "cpu",
                cpu_sev,
                cpu_val,
                cpu_thresh,
                {
                    "Critical": (
                        "Critical CPU Usage Detected",
                        f"CPU utilization reached {cpu_val:.1f}%, exceeding critical threshold ({cpu_crit:.0f}%).",
                    ),
                    "Warning": (
                        "High CPU Usage Warning",
                        f"CPU utilization reached {cpu_val:.1f}%, exceeding warning threshold ({cpu_warn:.0f}%).",
                    ),
                    "Normal": (
                        "CPU Usage Normalized",
                        f"CPU utilization returned to normal at {cpu_val:.1f}%.",
                    ),
                },
            ),
            (
                "ram",
                ram_sev,
                ram_val,
                ram_warn,
                {
                    "Warning": (
                        "High Memory Usage Warning",
                        f"RAM utilization reached {ram_val:.1f}%, exceeding threshold ({ram_warn:.0f}%).",
                    ),
                    "Normal": (
                        "Memory Usage Normalized",
                        f"RAM utilization returned to normal at {ram_val:.1f}%.",
                    ),
                },
            ),
            (
                "disk",
                disk_sev,
                disk_val,
                disk_warn,
                {
                    "Critical": (
                        "Critical Disk Usage Detected",
                        f"Disk utilization reached {disk_val:.1f}%, exceeding critical threshold ({disk_warn:.0f}%).",
                    ),
                    "Warning": (
                        "High Disk Usage Warning",
                        f"Disk utilization reached {disk_val:.1f}%, exceeding warning threshold ({disk_warn:.0f}%).",
                    ),
                    "Normal": (
                        "Disk Usage Normalized",
                        f"Disk utilization returned to normal at {disk_val:.1f}%.",
                    ),
                },
            ),
        ]

        with self._lock:
            for metric_type, new_sev, val, thresh, messages in checks:
                prev_sev = self._active_states.get(metric_type, "Normal")
                if new_sev == prev_sev:
                    continue

                # Emit alert on escalation/change, or recovery back to Normal
                if new_sev in messages:
                    title, description = messages[new_sev]
                    alert = self.db.create_alert(
                        title=title,
                        description=description,
                        severity=new_sev,
                        metric_type=metric_type,
                        metric_value=val,
                        threshold_value=thresh,
                        timestamp=ts,
                    )
                    generated.append(alert)
                self._active_states[metric_type] = new_sev

        # Dispatch email & OS desktop notifications outside the state lock
        now_mono = time.monotonic()
        for alert in generated:
            if alert["severity"] in ("Warning", "Critical"):
                email_key = (str(alert.get("metric_type", "")), str(alert["severity"]))
                last_sent = self._last_email_sent_at.get(email_key, 0.0)
                if now_mono - last_sent >= 60.0:
                    self._last_email_sent_at[email_key] = now_mono
                    self.send_alert_email(alert, async_send=True)
                self.send_desktop_notification(alert, async_send=True)

        return generated

    def send_desktop_notification(
        self,
        alert: dict[str, Any],
        async_send: bool = True,
        force: bool = False,
    ) -> bool:
        """Display a native OS toast notification (works even outside the browser)."""
        if os.environ.get("SERVERPULSE_DISABLE_DESKTOP_NOTIFY") == "1" and not force:
            return False

        cfg = self.db.get_settings()
        if not force and not cfg.get("desktop_alerts_enabled", True):
            return False

        severity = str(alert.get("severity", "Warning"))
        title_raw = f"SERVERPULSE {severity}: {alert.get('title', 'Threshold Alert')}"
        body_raw = str(alert.get("description") or "A server resource threshold was crossed.")

        def _dispatch() -> bool:
            try:
                if os.name == "nt":
                    safe_title = xml_escape(title_raw[:120])
                    safe_body = xml_escape(body_raw[:240])
                    scenario = "alarm" if severity == "Critical" else "reminder"
                    ps_script = (
                        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null\n"
                        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null\n"
                        "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument\n"
                        f"$xml.LoadXml('<toast scenario=\"{scenario}\"><visual><binding template=\"ToastText02\"><text id=\"1\">{safe_title}</text><text id=\"2\">{safe_body}</text></binding></visual></toast>')\n"
                        "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)\n"
                        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("
                        "'{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'"
                        ").Show($toast)\n"
                    )
                    encoded = base64.b64encode(ps_script.encode("utf-16le")).decode("ascii")
                    create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                    subprocess.Popen(
                        [
                            "powershell",
                            "-NoProfile",
                            "-WindowStyle",
                            "Hidden",
                            "-EncodedCommand",
                            encoded,
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=create_no_window,
                    )
                    return True

                if sys.platform == "darwin" and shutil.which("osascript"):
                    script = f'display notification "{body_raw}" with title "{title_raw}"'
                    subprocess.Popen(["osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    return True

                if shutil.which("notify-send"):
                    subprocess.Popen(
                        ["notify-send", "-u", "critical" if severity == "Critical" else "normal", title_raw, body_raw],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    return True
            except Exception:
                return False
            return False

        if async_send:
            threading.Thread(target=_dispatch, name="serverpulse-desktop-notify", daemon=True).start()
            return True
        return _dispatch()

    def send_alert_email(
        self,
        alert: dict[str, Any],
        async_send: bool = True,
        force: bool = False,
        recipient_override: str | None = None,
    ) -> dict[str, Any] | None:
        """Send an email notification for an alert using configured SMTP settings."""
        cfg = self.db.get_settings(include_secrets=True)
        enabled = bool(cfg.get("alert_email_enabled"))
        recipient = (recipient_override or cfg.get("alert_email_to") or "").strip()

        if not force and (not enabled or not recipient):
            return None
        if not recipient:
            raise ValueError("Recipient email address is required.")

        def _deliver() -> dict[str, Any]:
            hostname = socket.gethostname()
            severity = alert.get("severity", "Warning")
            title = alert.get("title", "Server Alert")
            subject = f"[SERVERPULSE][{severity}] {title} ({hostname})"

            smtp_host = str(cfg.get("smtp_host") or "smtp.gmail.com").strip()
            smtp_port = int(cfg.get("smtp_port") or 587)
            smtp_user = str(cfg.get("smtp_username") or "").strip()
            smtp_pass = str(cfg.get("smtp_password") or os.environ.get("SMTP_PASSWORD", "")).strip()
            use_tls = bool(cfg.get("smtp_use_tls", True))

            sender = smtp_user or f"serverpulse@{hostname}"
            body = (
                f"SERVERPULSE Alert Notification\n"
                f"{'=' * 40}\n"
                f"Host      : {hostname}\n"
                f"Severity  : {severity}\n"
                f"Title     : {title}\n"
                f"Details   : {alert.get('description', '')}\n"
                f"Metric    : {str(alert.get('metric_type', 'system')).upper()}\n"
                f"Value     : {alert.get('metric_value', 'N/A')}%\n"
                f"Threshold : {alert.get('threshold_value', 'N/A')}%\n"
                f"Timestamp : {alert.get('timestamp', '')}\n"
            )

            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = sender
            msg["To"] = recipient
            msg.set_content(body)

            try:
                if not smtp_host:
                    raise ValueError("SMTP host is not configured.")
                if smtp_host in ("smtp.gmail.com", "smtp.office365.com") and (not smtp_user or not smtp_pass):
                    raise ValueError(
                        "SMTP sender email and App Password are required for external mail servers."
                    )

                if smtp_port == 465:
                    with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=15) as server:
                        if smtp_user and smtp_pass:
                            server.login(smtp_user, smtp_pass)
                        server.send_message(msg)
                else:
                    with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
                        server.ehlo()
                        if use_tls:
                            server.starttls()
                            server.ehlo()
                        if smtp_user and smtp_pass:
                            server.login(smtp_user, smtp_pass)
                        server.send_message(msg)

                return self.db.log_email_delivery(
                    recipient=recipient,
                    subject=subject,
                    status="Sent",
                    detail=f"Delivered via {smtp_host}:{smtp_port}",
                    alert_id=alert.get("id"),
                )
            except (smtplib.SMTPAuthenticationError, smtplib.SMTPServerDisconnected) as exc:
                hint = str(exc)
                if "gmail.com" in smtp_host.lower():
                    hint = (
                        f"{exc}. For Gmail, use a 16-character Google App Password "
                        "(Google Account -> Security -> 2-Step Verification -> App passwords), "
                        "not your regular Gmail password."
                    )
                return self.db.log_email_delivery(
                    recipient=recipient,
                    subject=subject,
                    status="Failed",
                    detail=hint,
                    alert_id=alert.get("id"),
                )
            except Exception as exc:
                return self.db.log_email_delivery(
                    recipient=recipient,
                    subject=subject,
                    status="Failed",
                    detail=str(exc),
                    alert_id=alert.get("id"),
                )

        if async_send:
            threading.Thread(target=_deliver, name="serverpulse-mailer", daemon=True).start()
            return {"status": "Queued", "recipient": recipient}
        return _deliver()

    def get_server_info(self) -> dict[str, Any]:
        """Collect static and runtime hardware/OS metadata for Server Health page."""
        try:
            uname = platform.uname()
            os_name = f"{uname.system} {uname.release}"
            architecture = uname.machine or platform.architecture()[0]
        except Exception:
            os_name = platform.platform()
            architecture = "Unknown"

        try:
            vm = psutil.virtual_memory()
            total_ram_gb = round(vm.total / BYTES_PER_GB, 2)
            avail_ram_gb = round(vm.available / BYTES_PER_GB, 2)
        except Exception:
            total_ram_gb = avail_ram_gb = 0.0

        try:
            boot_ts = psutil.boot_time()
            uptime_seconds = max(0.0, time.time() - boot_ts)
            uptime_str = format_uptime(uptime_seconds)
            boot_time_str = datetime.fromtimestamp(boot_ts).strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            uptime_str = "Unavailable"
            boot_time_str = "Unavailable"

        partitions_info: list[dict[str, Any]] = []
        try:
            for part in psutil.disk_partitions(all=False):
                try:
                    usage = psutil.disk_usage(part.mountpoint)
                    partitions_info.append(
                        {
                            "device": part.device,
                            "mountpoint": part.mountpoint,
                            "fstype": part.fstype or "Unknown",
                            "total_gb": round(usage.total / BYTES_PER_GB, 2),
                            "used_gb": round(usage.used / BYTES_PER_GB, 2),
                            "free_gb": round(usage.free / BYTES_PER_GB, 2),
                            "percent": round(float(usage.percent), 1),
                        }
                    )
                except (PermissionError, OSError):
                    continue
        except Exception:
            pass

        if not partitions_info:
            root_path = self._get_primary_disk_path()
            try:
                usage = psutil.disk_usage(root_path)
                partitions_info.append(
                    {
                        "device": root_path,
                        "mountpoint": root_path,
                        "fstype": "Unknown",
                        "total_gb": round(usage.total / BYTES_PER_GB, 2),
                        "used_gb": round(usage.used / BYTES_PER_GB, 2),
                        "free_gb": round(usage.free / BYTES_PER_GB, 2),
                        "percent": round(float(usage.percent), 1),
                    }
                )
            except Exception:
                pass

        try:
            cpu_freq = psutil.cpu_freq()
            cpu_freq_mhz = round(cpu_freq.current, 0) if cpu_freq else None
        except Exception:
            cpu_freq_mhz = None

        in_container = os.path.exists("/.dockerenv")

        return {
            "hostname": socket.gethostname(),
            "os": os_name,
            "os_version": platform.version(),
            "architecture": architecture,
            "python_version": sys.version.split()[0],
            "cpu_cores_logical": psutil.cpu_count(logical=True) or 0,
            "cpu_cores_physical": psutil.cpu_count(logical=False) or psutil.cpu_count(logical=True) or 0,
            "cpu_freq_mhz": cpu_freq_mhz,
            "total_ram_gb": total_ram_gb,
            "available_ram_gb": avail_ram_gb,
            "disks": partitions_info,
            "uptime": uptime_str,
            "boot_time": boot_time_str,
            "server_status": "Running",
            "containerized": in_container,
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    def start_background_collector(self) -> None:
        """Start daemon thread that periodically samples metrics and writes to SQLite."""
        if self._worker_thread and self._worker_thread.is_alive():
            return

        self._stop_event.clear()

        def _loop() -> None:
            # Record an immediate initial sample so history/charts have data right away
            try:
                self.collect_metrics(persist=True)
            except Exception:
                pass

            while not self._stop_event.is_set():
                try:
                    interval = int(self.db.get_settings().get("refresh_interval", 2))
                except Exception:
                    interval = 2
                interval = max(1, min(interval, 60))

                if self._stop_event.wait(timeout=interval):
                    break
                try:
                    self.collect_metrics(persist=True)
                except Exception:
                    pass

        self._worker_thread = threading.Thread(
            target=_loop,
            name="serverpulse-collector",
            daemon=True,
        )
        self._worker_thread.start()

    def stop_background_collector(self) -> None:
        """Signal the background collector thread to stop."""
        self._stop_event.set()
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)
