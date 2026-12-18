"""Gunicorn configuration with OpenTelemetry initialization in post_fork."""

import os

port = os.environ.get("PORT", "8000")
bind = f"0.0.0.0:{port}"
workers = int(os.environ.get("GUNICORN_WORKERS", "2"))
accesslog = "-"
errorlog = "-"


def post_fork(server, worker):
    from mysite.telemetry import init_telemetry

    init_telemetry()


def worker_exit(server, worker):
    from mysite.telemetry import shutdown_telemetry

    shutdown_telemetry()
