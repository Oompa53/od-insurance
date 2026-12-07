"""Gunicorn settings for OD Insurance (Railway or any host).

SQLite and the background payment/overdose poller must run in exactly ONE process, so this is always a
single worker with threads. Start with:  gunicorn -c gunicorn.conf.py app:app
"""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '5000')}"
workers = 1                       # never more: one SQLite writer, one poller
worker_class = "gthread"
threads = int(os.environ.get("GUNICORN_THREADS", "8"))
timeout = 60
graceful_timeout = 20
preload_app = False
accesslog = None                  # request URLs never contain keys, but keep logs quiet anyway
errorlog = "-"
loglevel = "info"


def post_worker_init(worker):
    # Start the poller inside the (single) worker. app.start_background() is also guarded by a file lock,
    # so even a misconfigured second worker or replica sharing the volume won't run a second poller.
    from app import start_background
    start_background()
