"""SQLite database layer for SERVERPULSE monitoring history, alerts, and settings."""

from __future__ import annotations

import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

DEFAULT_DB_PATH = os.environ.get(
    "MONITORING_DB_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "monitoring.db"),
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "cpu_warning_threshold": 80.0,
    "cpu_critical_threshold": 90.0,
    "ram_warning_threshold": 85.0,
    "disk_warning_threshold": 90.0,
    "refresh_interval": 2,
    "popup_alerts_enabled": True,
    "desktop_alerts_enabled": True,
    "alert_email_enabled": False,
    "alert_email_to": "",
    "smtp_host": "smtp.gmail.com",
    "smtp_port": 587,
    "smtp_username": "",
    "smtp_password": "",
    "smtp_use_tls": True,
}

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class MonitoringDatabase:
    """Thread-safe SQLite storage manager for SERVERPULSE."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path or DEFAULT_DB_PATH
        self._lock = threading.Lock()
        self.init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def init_db(self) -> None:
        """Create tables and seed default settings if missing."""
        db_dir = os.path.dirname(os.path.abspath(self.db_path))
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)

        with self._lock:
            with self._connect() as conn:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS metrics_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp TEXT NOT NULL,
                        cpu_percent REAL NOT NULL,
                        ram_percent REAL NOT NULL,
                        ram_used_gb REAL NOT NULL,
                        ram_total_gb REAL NOT NULL,
                        disk_percent REAL NOT NULL,
                        disk_used_gb REAL NOT NULL,
                        disk_total_gb REAL NOT NULL,
                        net_upload_kbps REAL NOT NULL,
                        net_download_kbps REAL NOT NULL,
                        net_sent_mb REAL NOT NULL,
                        net_recv_mb REAL NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_metrics_timestamp
                    ON metrics_history(timestamp)
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS alerts (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        description TEXT NOT NULL,
                        severity TEXT NOT NULL,
                        metric_type TEXT NOT NULL,
                        metric_value REAL,
                        threshold_value REAL,
                        acknowledged INTEGER NOT NULL DEFAULT 0,
                        timestamp TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_alerts_timestamp
                    ON alerts(timestamp)
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS settings (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS email_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        alert_id INTEGER,
                        recipient TEXT NOT NULL,
                        subject TEXT NOT NULL,
                        status TEXT NOT NULL,
                        detail TEXT,
                        timestamp TEXT NOT NULL
                    )
                    """
                )

                for key, value in DEFAULT_SETTINGS.items():
                    conn.execute(
                        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                        (key, str(value)),
                    )

                count_row = conn.execute("SELECT COUNT(*) AS cnt FROM alerts").fetchone()
                if count_row and count_row["cnt"] == 0:
                    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    conn.execute(
                        """
                        INSERT INTO alerts (
                            title, description, severity, metric_type,
                            metric_value, threshold_value, acknowledged, timestamp
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            "Monitoring Agent Initialized",
                            "SERVERPULSE real-time system monitor started with healthy baseline thresholds.",
                            "Normal",
                            "system",
                            0.0,
                            0.0,
                            1,
                            now_str,
                        ),
                    )
                conn.commit()

    def record_metrics(self, metrics: dict[str, Any]) -> int:
        """Persist a single metrics snapshot into metrics_history."""
        timestamp = metrics.get("timestamp") or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            with self._connect() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO metrics_history (
                        timestamp, cpu_percent, ram_percent, ram_used_gb, ram_total_gb,
                        disk_percent, disk_used_gb, disk_total_gb,
                        net_upload_kbps, net_download_kbps, net_sent_mb, net_recv_mb
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        timestamp,
                        float(metrics["cpu"]["percent"]),
                        float(metrics["memory"]["percent"]),
                        float(metrics["memory"]["used_gb"]),
                        float(metrics["memory"]["total_gb"]),
                        float(metrics["disk"]["percent"]),
                        float(metrics["disk"]["used_gb"]),
                        float(metrics["disk"]["total_gb"]),
                        float(metrics["network"]["upload_kbps"]),
                        float(metrics["network"]["download_kbps"]),
                        float(metrics["network"]["sent_mb"]),
                        float(metrics["network"]["recv_mb"]),
                    ),
                )
                conn.commit()
                return int(cursor.lastrowid)

    def get_history(
        self,
        date_filter: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Retrieve historical metrics records, optionally filtered by YYYY-MM-DD."""
        safe_limit = max(1, min(int(limit), 2000))
        query = """
            SELECT id, timestamp, cpu_percent, ram_percent, ram_used_gb, ram_total_gb,
                   disk_percent, disk_used_gb, disk_total_gb,
                   net_upload_kbps, net_download_kbps, net_sent_mb, net_recv_mb
            FROM metrics_history
        """
        params: list[Any] = []
        if date_filter:
            query += " WHERE substr(timestamp, 1, 10) = ?"
            params.append(date_filter.strip())

        query += " ORDER BY id DESC LIMIT ?"
        params.append(safe_limit)

        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(query, params).fetchall()
                return [dict(row) for row in rows]

    def get_latest_alert_for_metric(self, metric_type: str) -> dict[str, Any] | None:
        """Fetch the most recent alert generated for a given metric_type."""
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT id, title, description, severity, metric_type,
                           metric_value, threshold_value, acknowledged, timestamp
                    FROM alerts
                    WHERE metric_type = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (metric_type,),
                ).fetchone()
                return dict(row) if row else None

    def create_alert(
        self,
        title: str,
        description: str,
        severity: str,
        metric_type: str,
        metric_value: float | None = None,
        threshold_value: float | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        """Insert a new alert record and return it."""
        ts = timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        acknowledged = 1 if severity == "Normal" else 0
        with self._lock:
            with self._connect() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO alerts (
                        title, description, severity, metric_type,
                        metric_value, threshold_value, acknowledged, timestamp
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        title,
                        description,
                        severity,
                        metric_type,
                        metric_value,
                        threshold_value,
                        acknowledged,
                        ts,
                    ),
                )
                conn.commit()
                alert_id = int(cursor.lastrowid)
                row = conn.execute(
                    "SELECT * FROM alerts WHERE id = ?",
                    (alert_id,),
                ).fetchone()
                return dict(row)

    def get_alerts(
        self,
        severity: str | None = None,
        date_filter: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return alerts ordered newest first, with optional severity and date filters."""
        safe_limit = max(1, min(int(limit), 1000))
        clauses: list[str] = []
        params: list[Any] = []

        if severity and severity.lower() != "all":
            clauses.append("LOWER(severity) = LOWER(?)")
            params.append(severity.strip())
        if date_filter:
            clauses.append("substr(timestamp, 1, 10) = ?")
            params.append(date_filter.strip())

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"""
            SELECT id, title, description, severity, metric_type,
                   metric_value, threshold_value, acknowledged, timestamp
            FROM alerts
            {where_sql}
            ORDER BY id DESC
            LIMIT ?
        """
        params.append(safe_limit)

        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(query, params).fetchall()
                return [dict(row) for row in rows]

    def get_latest_alert(self) -> dict[str, Any] | None:
        """Fetch the single most recent alert across all metrics."""
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT id, title, description, severity, metric_type,
                           metric_value, threshold_value, acknowledged, timestamp
                    FROM alerts
                    ORDER BY id DESC
                    LIMIT 1
                    """
                ).fetchone()
                return dict(row) if row else None

    def log_email_delivery(
        self,
        recipient: str,
        subject: str,
        status: str,
        detail: str = "",
        alert_id: int | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        """Record an email alert delivery attempt."""
        ts = timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            with self._connect() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO email_logs (alert_id, recipient, subject, status, detail, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (alert_id, recipient, subject, status, detail, ts),
                )
                conn.commit()
                row = conn.execute(
                    "SELECT * FROM email_logs WHERE id = ?",
                    (int(cursor.lastrowid),),
                ).fetchone()
                return dict(row)

    def get_email_logs(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return recent email notification delivery logs."""
        safe_limit = max(1, min(int(limit), 200))
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT id, alert_id, recipient, subject, status, detail, timestamp
                    FROM email_logs
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
                return [dict(row) for row in rows]

    def get_active_alert_count(self) -> int:
        """Count unacknowledged Warning/Critical alerts for the sidebar badge."""
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt
                    FROM alerts
                    WHERE acknowledged = 0 AND severity IN ('Warning', 'Critical')
                    """
                ).fetchone()
                return int(row["cnt"]) if row else 0

    def acknowledge_alerts(self, alert_id: int | None = None) -> int:
        """Mark one alert or all active alerts as acknowledged."""
        with self._lock:
            with self._connect() as conn:
                if alert_id is not None:
                    cur = conn.execute(
                        "UPDATE alerts SET acknowledged = 1 WHERE id = ?",
                        (alert_id,),
                    )
                else:
                    cur = conn.execute(
                        "UPDATE alerts SET acknowledged = 1 WHERE acknowledged = 0"
                    )
                conn.commit()
                return int(cur.rowcount)

    def clear_history(self, scope: str = "all") -> dict[str, int]:
        """Clear metrics history and/or alerts based on scope ('metrics', 'alerts', 'all')."""
        deleted = {"metrics": 0, "alerts": 0}
        with self._lock:
            with self._connect() as conn:
                if scope in ("metrics", "all"):
                    cur = conn.execute("DELETE FROM metrics_history")
                    deleted["metrics"] = int(cur.rowcount)
                if scope in ("alerts", "all"):
                    cur = conn.execute("DELETE FROM alerts")
                    deleted["alerts"] = int(cur.rowcount)
                    conn.execute("DELETE FROM email_logs")
                conn.commit()
        return deleted

    @staticmethod
    def _parse_bool(raw: Any) -> bool:
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "yes", "on")

    def get_settings(self, include_secrets: bool = False) -> dict[str, Any]:
        """Retrieve persistent monitoring thresholds, polling interval, and notification config."""
        settings: dict[str, Any] = dict(DEFAULT_SETTINGS)
        int_keys = {"refresh_interval", "smtp_port"}
        float_keys = {
            "cpu_warning_threshold",
            "cpu_critical_threshold",
            "ram_warning_threshold",
            "disk_warning_threshold",
        }
        bool_keys = {
            "popup_alerts_enabled",
            "desktop_alerts_enabled",
            "alert_email_enabled",
            "smtp_use_tls",
        }

        with self._lock:
            with self._connect() as conn:
                rows = conn.execute("SELECT key, value FROM settings").fetchall()
                for row in rows:
                    key = row["key"]
                    raw = row["value"]
                    if key in int_keys:
                        settings[key] = int(float(raw))
                    elif key in float_keys:
                        settings[key] = float(raw)
                    elif key in bool_keys:
                        settings[key] = self._parse_bool(raw)
                    else:
                        settings[key] = str(raw)

        has_password = bool(settings.get("smtp_password"))
        settings["smtp_password_set"] = has_password
        if not include_secrets:
            settings["smtp_password"] = ""
        return settings

    def update_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        """Validate and persist updated monitoring and notification settings."""
        current = self.get_settings(include_secrets=True)
        merged = dict(current)

        numeric_bounds = {
            "cpu_warning_threshold": (1.0, 99.0),
            "cpu_critical_threshold": (2.0, 100.0),
            "ram_warning_threshold": (1.0, 100.0),
            "disk_warning_threshold": (1.0, 100.0),
            "refresh_interval": (1, 60),
            "smtp_port": (1, 65535),
        }

        for key, (min_val, max_val) in numeric_bounds.items():
            if key in updates and updates[key] is not None and updates[key] != "":
                try:
                    val = int(updates[key]) if key in ("refresh_interval", "smtp_port") else float(updates[key])
                except (TypeError, ValueError) as exc:
                    raise ValueError(f"Invalid value for '{key}'.") from exc
                if val < min_val or val > max_val:
                    raise ValueError(
                        f"'{key}' must be between {min_val} and {max_val}."
                    )
                merged[key] = val

        for bool_key in ("popup_alerts_enabled", "desktop_alerts_enabled", "alert_email_enabled", "smtp_use_tls"):
            if bool_key in updates and updates[bool_key] is not None:
                merged[bool_key] = self._parse_bool(updates[bool_key])

        for str_key in ("alert_email_to", "smtp_host", "smtp_username"):
            if str_key in updates and updates[str_key] is not None:
                merged[str_key] = str(updates[str_key]).strip()

        if "@" in merged.get("smtp_host", ""):
            raise ValueError(
                "SMTP Host must be a server hostname (e.g., smtp.gmail.com), not an email address."
            )

        if updates.get("clear_smtp_password"):
            merged["smtp_password"] = ""
        elif updates.get("smtp_password"):
            merged["smtp_password"] = str(updates["smtp_password"])

        if merged["alert_email_to"] and not EMAIL_REGEX.match(merged["alert_email_to"]):
            raise ValueError("Please enter a valid recipient email address.")

        if merged["alert_email_enabled"] and not merged["alert_email_to"]:
            raise ValueError("Recipient email address is required when email alerts are enabled.")

        # Ensure critical CPU threshold stays above warning threshold when warning is raised
        if merged["cpu_critical_threshold"] <= merged["cpu_warning_threshold"]:
            if "cpu_critical_threshold" in updates:
                raise ValueError(
                    "CPU critical threshold must be greater than CPU warning threshold."
                )
            merged["cpu_critical_threshold"] = min(
                100.0, merged["cpu_warning_threshold"] + 10.0
            )

        with self._lock:
            with self._connect() as conn:
                for key, value in merged.items():
                    if key == "smtp_password_set":
                        continue
                    conn.execute(
                        """
                        INSERT INTO settings (key, value) VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value = excluded.value
                        """,
                        (key, str(value)),
                    )
                conn.commit()
        return self.get_settings(include_secrets=False)
