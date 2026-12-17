"""Automated unit and integration tests for SERVERPULSE."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime
from unittest.mock import MagicMock, patch

# Ensure project root is importable when running via unittest or pytest
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app import create_app


class ServerPulseTestCase(unittest.TestCase):
    """End-to-end API, database, alert, and page rendering tests."""

    def setUp(self) -> None:
        self._prev_notify_flag = os.environ.get("SERVERPULSE_DISABLE_DESKTOP_NOTIFY")
        os.environ["SERVERPULSE_DISABLE_DESKTOP_NOTIFY"] = "1"
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.temp_dir.name, "test_monitoring.db")
        self.app = create_app(db_path=self.db_path, start_collector=False)
        self.app.config["TESTING"] = True
        self.client = self.app.test_client()
        self.db = self.app.config["DB"]
        self.monitor = self.app.config["MONITOR"]

    def tearDown(self) -> None:
        self.monitor.stop_background_collector()
        self.temp_dir.cleanup()
        if self._prev_notify_flag is None:
            os.environ.pop("SERVERPULSE_DISABLE_DESKTOP_NOTIFY", None)
        else:
            os.environ["SERVERPULSE_DISABLE_DESKTOP_NOTIFY"] = self._prev_notify_flag

    def test_all_pages_render(self) -> None:
        routes = [
            ("/", b"SERVERPULSE"),
            ("/health", b"Server Health"),
            ("/analytics", b"Performance Analytics"),
            ("/alerts", b"Alerts"),
            ("/history", b"Monitoring History"),
            ("/settings", b"Monitoring Settings"),
        ]
        for route, marker in routes:
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f"Route {route} failed")
            self.assertIn(marker, res.data)

    def test_api_metrics_returns_real_system_data(self) -> None:
        res = self.client.get("/api/metrics?persist=1")
        self.assertEqual(res.status_code, 200)
        data = res.get_json()

        self.assertEqual(data["status"], "Running")
        self.assertIn("timestamp", data)
        self.assertIn("uptime", data)
        self.assertGreaterEqual(data["cpu"]["percent"], 0.0)
        self.assertGreater(data["memory"]["total_gb"], 0.0)
        self.assertGreater(data["disk"]["total_gb"], 0.0)
        self.assertIn("upload_kbps", data["network"])
        self.assertIn("download_kbps", data["network"])

    def test_api_server_info(self) -> None:
        res = self.client.get("/api/server-info")
        self.assertEqual(res.status_code, 200)
        info = res.get_json()

        self.assertTrue(info["hostname"])
        self.assertTrue(info["os"])
        self.assertTrue(info["python_version"])
        self.assertGreater(info["cpu_cores_logical"], 0)
        self.assertGreater(info["total_ram_gb"], 0.0)
        self.assertIsInstance(info["disks"], list)
        self.assertEqual(info["server_status"], "Running")

    def test_settings_persistence_and_validation(self) -> None:
        res = self.client.get("/api/settings")
        self.assertEqual(res.status_code, 200)
        defaults = res.get_json()
        self.assertEqual(defaults["cpu_warning_threshold"], 80.0)
        self.assertEqual(defaults["refresh_interval"], 2)

        update_res = self.client.post(
            "/api/settings",
            json={
                "cpu_warning_threshold": 75,
                "cpu_critical_threshold": 92,
                "ram_warning_threshold": 82,
                "disk_warning_threshold": 88,
                "refresh_interval": 5,
            },
        )
        self.assertEqual(update_res.status_code, 200)
        saved = update_res.get_json()["settings"]
        self.assertEqual(saved["cpu_warning_threshold"], 75.0)
        self.assertEqual(saved["refresh_interval"], 5)

        # Invalid critical <= warning should return HTTP 400
        bad_res = self.client.post(
            "/api/settings",
            json={
                "cpu_warning_threshold": 85,
                "cpu_critical_threshold": 80,
            },
        )
        self.assertEqual(bad_res.status_code, 400)

    def test_alert_generation_and_deduplication(self) -> None:
        cfg = {
            "cpu_warning_threshold": 80.0,
            "cpu_critical_threshold": 90.0,
            "ram_warning_threshold": 85.0,
            "disk_warning_threshold": 90.0,
        }

        sample_warn = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "cpu": {"percent": 84.5},
            "memory": {"percent": 50.0},
            "disk": {"percent": 40.0},
        }
        first = self.monitor.evaluate_alerts(sample_warn, cfg)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0]["severity"], "Warning")
        self.assertEqual(first[0]["metric_type"], "cpu")

        # Same condition again must NOT generate a duplicate alert
        duplicate = self.monitor.evaluate_alerts(sample_warn, cfg)
        self.assertEqual(len(duplicate), 0)

        # Escalating to Critical must generate a Critical alert
        sample_crit = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "cpu": {"percent": 95.2},
            "memory": {"percent": 50.0},
            "disk": {"percent": 40.0},
        }
        crit = self.monitor.evaluate_alerts(sample_crit, cfg)
        self.assertEqual(len(crit), 1)
        self.assertEqual(crit[0]["severity"], "Critical")

        # Returning below threshold emits a single Normal recovery alert
        sample_norm = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "cpu": {"percent": 32.0},
            "memory": {"percent": 50.0},
            "disk": {"percent": 40.0},
        }
        recovered = self.monitor.evaluate_alerts(sample_norm, cfg)
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["severity"], "Normal")

    def test_history_storage_filtering_and_clear(self) -> None:
        self.client.get("/api/metrics?persist=1")
        self.client.get("/api/metrics?persist=1")

        today = datetime.now().strftime("%Y-%m-%d")
        res = self.client.get(f"/api/history?date={today}")
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertGreaterEqual(body["count"], 2)

        # Clear metrics only
        del_res = self.client.delete("/api/history", json={"scope": "metrics"})
        self.assertEqual(del_res.status_code, 200)
        after = self.client.get("/api/history").get_json()
        self.assertEqual(after["count"], 0)

    def test_acknowledge_alerts(self) -> None:
        self.db.create_alert(
            title="Test CPU Warning",
            description="Synthetic warning for test.",
            severity="Warning",
            metric_type="cpu",
            metric_value=88.0,
            threshold_value=80.0,
        )
        alerts_before = self.client.get("/api/alerts").get_json()
        self.assertGreaterEqual(alerts_before["summary"]["active_count"], 1)

        ack_res = self.client.post("/api/alerts/acknowledge", json={})
        self.assertEqual(ack_res.status_code, 200)
        self.assertEqual(ack_res.get_json()["active_count"], 0)

    def test_email_notification_settings_and_masking(self) -> None:
        # Invalid email should fail validation
        bad_email = self.client.post(
            "/api/settings",
            json={"alert_email_enabled": True, "alert_email_to": "not-an-email"},
        )
        self.assertEqual(bad_email.status_code, 400)

        # Email address in smtp_host should fail validation clearly
        bad_host = self.client.post(
            "/api/settings",
            json={"smtp_host": "sender@gmail.com"},
        )
        self.assertEqual(bad_host.status_code, 400)

        # Valid email and SMTP credentials save persistently with masked password
        good_res = self.client.post(
            "/api/settings",
            json={
                "alert_email_enabled": True,
                "alert_email_to": "student@example.com",
                "popup_alerts_enabled": True,
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 587,
                "smtp_username": "sender@example.com",
                "smtp_password": "secret-app-password",
            },
        )
        self.assertEqual(good_res.status_code, 200)
        saved = good_res.get_json()["settings"]
        self.assertEqual(saved["alert_email_to"], "student@example.com")
        self.assertTrue(saved["alert_email_enabled"])
        self.assertTrue(saved["smtp_password_set"])
        self.assertEqual(saved["smtp_password"], "")

    def test_popup_test_alert_and_email_delivery_logging(self) -> None:
        self.client.post(
            "/api/settings",
            json={
                "alert_email_enabled": True,
                "alert_email_to": "recipient@example.com",
                "smtp_host": "smtp.gmail.com",
                "smtp_port": 587,
                "smtp_username": "sender@example.com",
                "smtp_password": "app-password",
            },
        )

        # Trigger test popup alert
        popup_res = self.client.post("/api/alerts/test", json={"severity": "Critical"})
        self.assertEqual(popup_res.status_code, 200)
        alert_id = popup_res.get_json()["alert"]["id"]

        # /api/metrics exposes latest_alert for frontend pop-up detection
        metrics_res = self.client.get("/api/metrics")
        self.assertEqual(metrics_res.status_code, 200)
        latest = metrics_res.get_json()["latest_alert"]
        self.assertIsNotNone(latest)
        self.assertGreaterEqual(latest["id"], alert_id)

        # Verify SMTP delivery and email_logs recording via mocked smtplib.SMTP
        mock_smtp_instance = MagicMock()
        mock_smtp_cls = MagicMock()
        mock_smtp_cls.return_value.__enter__.return_value = mock_smtp_instance

        with patch("monitor.smtplib.SMTP", mock_smtp_cls):
            email_res = self.client.post(
                "/api/alerts/test-email",
                json={"recipient": "recipient@example.com"},
            )
        self.assertEqual(email_res.status_code, 200)
        self.assertEqual(email_res.get_json()["log"]["status"], "Sent")
        mock_smtp_instance.login.assert_called_once_with("sender@example.com", "app-password")
        mock_smtp_instance.send_message.assert_called_once()

        logs_res = self.client.get("/api/email-logs")
        self.assertEqual(logs_res.status_code, 200)
        self.assertGreaterEqual(len(logs_res.get_json()["logs"]), 1)

    def test_windows_desktop_notification_dispatch(self) -> None:
        alert = {
            "title": "High CPU Usage Warning",
            "description": "CPU reached 92% while gaming.",
            "severity": "Critical",
        }
        with patch("monitor.subprocess.Popen") as mock_popen:
            dispatched = self.monitor.send_desktop_notification(
                alert, async_send=False, force=True
            )
        if os.name == "nt":
            self.assertTrue(dispatched)
            mock_popen.assert_called_once()
            cmd = mock_popen.call_args[0][0]
            self.assertEqual(cmd[0], "powershell")
            self.assertIn("-EncodedCommand", cmd)


if __name__ == "__main__":
    unittest.main()
