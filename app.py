"""Flask application and REST API for SERVERPULSE."""

from __future__ import annotations

import os
from typing import Any

from flask import Flask, jsonify, render_template, request

from database import MonitoringDatabase
from monitor import SystemMonitor


def create_app(
    db_path: str | None = None,
    start_collector: bool = True,
) -> Flask:
    """Create and configure the SERVERPULSE Flask application."""
    app = Flask(__name__)

    db = MonitoringDatabase(db_path=db_path)
    monitor = SystemMonitor(db=db)

    app.config["DB"] = db
    app.config["MONITOR"] = monitor

    if start_collector:
        # Avoid launching duplicate collector threads when Flask's debug reloader spawns a parent watcher
        is_reloader_parent = (
            os.environ.get("FLASK_DEBUG") == "1"
            and os.environ.get("WERKZEUG_RUN_MAIN") != "true"
        )
        if not is_reloader_parent:
            monitor.start_background_collector()

    # ------------------------------------------------------------------
    # Frontend Page Routes
    # ------------------------------------------------------------------

    @app.route("/")
    def overview_page() -> str:
        return render_template("index.html", active_page="overview")

    @app.route("/health")
    def health_page() -> str:
        return render_template("health.html", active_page="health")

    @app.route("/analytics")
    def analytics_page() -> str:
        return render_template("analytics.html", active_page="analytics")

    @app.route("/alerts")
    def alerts_page() -> str:
        return render_template("alerts.html", active_page="alerts")

    @app.route("/history")
    def history_page() -> str:
        return render_template("history.html", active_page="history")

    @app.route("/settings")
    def settings_page() -> str:
        return render_template("settings.html", active_page="settings")

    # ------------------------------------------------------------------
    # REST API Endpoints
    # ------------------------------------------------------------------

    @app.route("/api/metrics", methods=["GET"])
    def api_metrics() -> Any:
        try:
            persist = request.args.get("persist", "0") == "1"
            metrics = monitor.collect_metrics(persist=persist)
            if not persist:
                monitor.evaluate_alerts(metrics, metrics.get("thresholds"))
                metrics["active_alerts"] = db.get_active_alert_count()
                metrics["latest_alert"] = db.get_latest_alert()
            return jsonify(metrics), 200
        except Exception as exc:
            return jsonify({"error": "Failed to collect system metrics", "detail": str(exc)}), 500

    @app.route("/api/alerts", methods=["GET"])
    def api_alerts() -> Any:
        try:
            severity = request.args.get("severity")
            date_filter = request.args.get("date")
            limit = int(request.args.get("limit", 100))
            alerts = db.get_alerts(severity=severity, date_filter=date_filter, limit=limit)
            all_alerts = db.get_alerts(limit=500)
            summary = {
                "total": len(all_alerts),
                "critical": sum(1 for a in all_alerts if a["severity"] == "Critical"),
                "warning": sum(1 for a in all_alerts if a["severity"] == "Warning"),
                "normal": sum(1 for a in all_alerts if a["severity"] == "Normal"),
                "active_count": db.get_active_alert_count(),
            }
            return jsonify({"alerts": alerts, "summary": summary}), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": "Failed to fetch alerts", "detail": str(exc)}), 500

    @app.route("/api/alerts/acknowledge", methods=["POST"])
    def api_acknowledge_alerts() -> Any:
        try:
            payload = request.get_json(silent=True) or {}
            alert_id = payload.get("alert_id")
            if alert_id is not None:
                alert_id = int(alert_id)
            updated = db.acknowledge_alerts(alert_id=alert_id)
            return jsonify(
                {
                    "acknowledged": updated,
                    "active_count": db.get_active_alert_count(),
                }
            ), 200
        except (TypeError, ValueError) as exc:
            return jsonify({"error": f"Invalid alert_id: {exc}"}), 400
        except Exception as exc:
            return jsonify({"error": "Failed to acknowledge alerts", "detail": str(exc)}), 500

    @app.route("/api/alerts/test", methods=["POST"])
    def api_test_alert() -> Any:
        try:
            payload = request.get_json(silent=True) or {}
            severity = str(payload.get("severity", "Warning"))
            if severity not in ("Warning", "Critical"):
                severity = "Warning"
            alert = db.create_alert(
                title=f"Test {severity} Threshold Alert",
                description="Simulated threshold alert triggered from dashboard to verify pop-up and email notifications.",
                severity=severity,
                metric_type="cpu",
                metric_value=92.5 if severity == "Critical" else 84.0,
                threshold_value=90.0 if severity == "Critical" else 80.0,
            )
            monitor.send_alert_email(alert, async_send=True)
            monitor.send_desktop_notification(alert, async_send=True)
            return jsonify(
                {
                    "message": "Test alert triggered.",
                    "alert": alert,
                    "active_count": db.get_active_alert_count(),
                }
            ), 200
        except Exception as exc:
            return jsonify({"error": "Failed to trigger test alert", "detail": str(exc)}), 500

    @app.route("/api/alerts/test-email", methods=["POST"])
    def api_test_email() -> Any:
        try:
            payload = request.get_json(silent=True) or {}
            recipient = str(payload.get("recipient") or "").strip() or None
            test_alert = {
                "id": None,
                "title": "SERVERPULSE Test Email Notification",
                "description": "This is a test notification confirming email alerts are configured for threshold breaches.",
                "severity": "Warning",
                "metric_type": "system",
                "metric_value": 85.0,
                "threshold_value": 80.0,
            }
            log_entry = monitor.send_alert_email(
                test_alert,
                async_send=False,
                force=True,
                recipient_override=recipient,
            )
            status_code = 200 if log_entry and log_entry["status"] == "Sent" else 400
            return jsonify(
                {
                    "message": (
                        f"Test email sent to {log_entry['recipient']}."
                        if status_code == 200
                        else f"Email delivery failed: {log_entry['detail']}"
                    ),
                    "log": log_entry,
                }
            ), status_code
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": "Failed to send test email", "detail": str(exc)}), 500

    @app.route("/api/email-logs", methods=["GET"])
    def api_email_logs() -> Any:
        try:
            limit = int(request.args.get("limit", 20))
            return jsonify({"logs": db.get_email_logs(limit=limit)}), 200
        except Exception as exc:
            return jsonify({"error": "Failed to fetch email logs", "detail": str(exc)}), 500

    @app.route("/api/history", methods=["GET"])
    def api_history() -> Any:
        try:
            date_filter = request.args.get("date")
            limit = int(request.args.get("limit", 150))
            history = db.get_history(date_filter=date_filter, limit=limit)
            alerts = db.get_alerts(date_filter=date_filter, limit=limit)
            return jsonify(
                {
                    "history": history,
                    "alerts": alerts,
                    "count": len(history),
                }
            ), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": "Failed to load monitoring history", "detail": str(exc)}), 500

    @app.route("/api/history", methods=["DELETE"])
    @app.route("/api/history/clear", methods=["POST"])
    def api_clear_history() -> Any:
        try:
            payload = request.get_json(silent=True) or {}
            scope = str(payload.get("scope", "all")).lower()
            if scope not in ("metrics", "alerts", "all"):
                return jsonify({"error": "Invalid scope. Use 'metrics', 'alerts', or 'all'."}), 400
            deleted = db.clear_history(scope=scope)
            return jsonify(
                {
                    "message": "History cleared successfully.",
                    "deleted": deleted,
                    "active_count": db.get_active_alert_count(),
                }
            ), 200
        except Exception as exc:
            return jsonify({"error": "Failed to clear history", "detail": str(exc)}), 500

    @app.route("/api/server-info", methods=["GET"])
    def api_server_info() -> Any:
        try:
            info = monitor.get_server_info()
            return jsonify(info), 200
        except Exception as exc:
            return jsonify({"error": "Failed to retrieve server information", "detail": str(exc)}), 500

    @app.route("/api/settings", methods=["GET", "POST"])
    def api_settings() -> Any:
        if request.method == "GET":
            try:
                return jsonify(db.get_settings()), 200
            except Exception as exc:
                return jsonify({"error": "Failed to load settings", "detail": str(exc)}), 500

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "JSON request body is required."}), 400

        try:
            updated = db.update_settings(payload)
            return jsonify(
                {
                    "message": "Settings updated successfully.",
                    "settings": updated,
                }
            ), 200
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except Exception as exc:
            return jsonify({"error": "Failed to update settings", "detail": str(exc)}), 500

    @app.route("/api/health-check", methods=["GET"])
    def api_health_check() -> Any:
        return jsonify({"status": "ok", "service": "SERVERPULSE"}), 200

    @app.errorhandler(404)
    def not_found(err: Any) -> Any:
        if request.path.startswith("/api/"):
            return jsonify({"error": "API endpoint not found"}), 404
        return render_template("index.html", active_page="overview"), 404

    return app


app = create_app(start_collector=os.environ.get("SERVERPULSE_DISABLE_COLLECTOR") != "1")


if __name__ == "__main__":
    host = os.environ.get("FLASK_HOST", "0.0.0.0")
    port = int(os.environ.get("FLASK_PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(host=host, port=port, debug=debug)
