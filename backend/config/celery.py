
"""Celery application (Phase 5). Tasks are thin wrappers around service functions; all business
rules live in the services so they run the same from Beat, a worker or a management command.

Local (Windows):  celery -A config worker -l info --pool=solo
                  celery -A config beat -l info
Production: run workers as needed but EXACTLY ONE beat process.
"""

import os
import ssl

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("cfs_operations")

# Load Celery configuration from Django settings.
app.config_from_object("django.conf:settings", namespace="CELERY")

# Enable TLS certificate verification only for secure Redis connections.
# Local redis:// connections do not require SSL.
broker_url = app.conf.broker_url or ""

if broker_url.startswith("rediss://"):
    app.conf.broker_use_ssl = {
        "ssl_cert_reqs": ssl.CERT_REQUIRED,
    }

# Configure SSL for Redis result backend only when one is configured.
result_backend = app.conf.result_backend or ""

if result_backend.startswith("rediss://"):
    app.conf.redis_backend_use_ssl = {
        "ssl_cert_reqs": ssl.CERT_REQUIRED,
    }

app.autodiscover_tasks()
