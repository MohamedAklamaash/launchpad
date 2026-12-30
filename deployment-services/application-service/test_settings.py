"""Minimal Django settings for running pytest against the application-service.

Mirrors infrastructure-service/test_settings.py: in-memory SQLite, no Redis/RabbitMQ
middleware. NOTE: a full migrate currently fails on the PRE-EXISTING Postgres-only
migration 0005 (ALTER TABLE ... ADD COLUMN IF NOT EXISTS), unrelated to MODE=dev.
"""
import os

os.environ.setdefault("MODE", "prod")
os.environ.setdefault("DJANGO_SECRET", "x" * 60)
os.environ.setdefault("JWT_SECRET", "x" * 40)
# AppConfig.ready() would otherwise start consumer threads that retry forever through the
# global time.sleep, so any test patching it sees them as thousands of calls.
os.environ["AMQP_CONSUMERS_ENABLED"] = "false"
os.environ.setdefault("DJANGO_PORT", "8003")
os.environ.setdefault("INTERNAL_API_TOKEN", "x" * 40)
# Deliberately unroutable (port 1 is never a broker) — defense in depth alongside the
# root conftest.py `no_real_broker` fixture, which patches ResilientPikaProducer's
# connect/publish for every test. If that patch is ever bypassed, a real connection
# attempt fails fast here instead of landing on whatever broker happens to be running on
# the developer's machine at the default port (see shared/resilience/amqp.py's connect()
# guard for the other half of this backstop). Assigned outright, not setdefault: a
# developer with RABBITMQ_URL exported in their shell (pointing at their real local
# broker, exactly the failure mode this guards against) must not be able to leak it in.
os.environ["RABBITMQ_URL"] = "amqp://guest:guest@127.0.0.1:1/"
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
os.environ.setdefault("REDIS_HOST", "localhost")
os.environ.setdefault("REDIS_PORT", "6379")
os.environ.setdefault("REDIS_PASSWORD", "")
os.environ.setdefault("REDIS_DB", "0")
os.environ.setdefault("DEPLOYMENT_MAX_INFRA_WORKERS", "5")

SECRET_KEY = "x" * 60
DEBUG = True
ALLOWED_HOSTS = ["*"]

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "api",
    "rest_framework",
]

MIDDLEWARE = []
ROOT_URLCONF = "core.urls"
APPEND_SLASH = True
AUTH_USER_MODEL = "api.User"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (),
    "DEFAULT_PERMISSION_CLASSES": (),
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True

INTERNAL_AUTH_EXEMPT_PATHS = []
INTERNAL_AUTH_HEADER_NAME = "X-INTERNAL-TOKEN"
INTERNAL_AUTH_TOKEN = "x" * 40

REDIS_HOST = "localhost"
REDIS_PORT = 6379
REDIS_PASSWORD = ""
REDIS_DB = 0

RATE_BUDGET_RUNTIME_LOGS_LIMIT = 30
RATE_BUDGET_RUNTIME_LOGS_WINDOW_SECONDS = 60
RUNTIME_LOGS_CURSOR_SECRET = "x" * 40

RATE_BUDGET_APP_METRICS_LIMIT = 60
RATE_BUDGET_APP_METRICS_WINDOW_SECONDS = 60

RATE_BUDGET_BUILD_LOGS_LIMIT = 40
RATE_BUDGET_BUILD_LOGS_WINDOW_SECONDS = 60

LOG_STREAM_MAX_CONCURRENT_PER_USER = 3
LOG_STREAM_MAX_DURATION_SECONDS = 600
LOG_STREAM_TICK_SECONDS = 2.0
LOG_STREAM_HEARTBEAT_SECONDS = 15
LOG_STREAM_MAX_PER_PROCESS = 24
LOG_STREAM_MAX_GLOBAL = 40
LOG_STREAM_AUTHZ_RECHECK_SECONDS = 30

PUBLIC_GATEWAY_URL = "http://localhost:8000"

LOGGING_CONFIG = None

# Per-app ceiling for Kubernetes applications. Fargate has a fixed CPU/memory ladder
# topping out at 4 vCPU / 30 GB; Kubernetes has no such ladder, so it gets its own
# ceiling rather than silently inheriting Fargate's.
EKS_MAX_APP_CPU = float(os.environ.get('EKS_MAX_APP_CPU', '64'))
EKS_MAX_APP_MEMORY = float(os.environ.get('EKS_MAX_APP_MEMORY', '256'))

MAX_SNI_CERTIFICATES_PER_LISTENER = 24
INFRASTRUCTURE_SERVICE_URL = "http://localhost:8002"

ORGS_ENABLED = False
SERVICE_NAME = "application-service"

# F7 ticket 7
PLATFORM_BUILD_MAX_CONCURRENT_PER_INFRA = int(os.environ.get('PLATFORM_BUILD_MAX_CONCURRENT_PER_INFRA', '2'))
PLATFORM_BUILD_MAX_PER_USER_PER_HOUR = int(os.environ.get('PLATFORM_BUILD_MAX_PER_USER_PER_HOUR', '20'))
PLATFORM_BUILD_MAX_PER_ORG_PER_HOUR = 40
DEPLOY_QUOTA_PER_USER_PER_HOUR = 30
DEPLOY_QUOTA_PER_ORG_PER_HOUR = 60

# H1: test-only key for Application.envs encryption (api/fields.py), generated fresh each
# test run rather than a fixed literal — a committed key-shaped string gets flagged by
# secret scanners (and is exactly the "copy this into prod" trap load_keys guards
# against) even when it's genuinely only ever used by pytest. See core/settings.py for the
# real MODE=dev/prod key-loading rules, which this file bypasses entirely (test_settings is
# not core.settings).
from cryptography.fernet import Fernet as _Fernet

APP_ENVS_ENCRYPTION_KEYS = (_Fernet.generate_key().decode(),)

# Same idea for the GitHub token seal: a fresh random key per run, never a literal.
import base64 as _base64

from shared.crypto.github_token import (
    load_keys as _load_github_token_keys,
)

GITHUB_TOKEN_ENCRYPTION_KEYS = _load_github_token_keys(_base64.b64encode(os.urandom(32)).decode(), is_dev=False)

PREVIEW_DEPLOYMENTS_ENABLED = False
SOURCE_PROVIDERS_ENABLED = False
FIX_PULL_REQUESTS_ENABLED = False
FIX_PULL_REQUESTS_PER_USER_PER_HOUR = 10
PREVIEW_DEPLOYMENTS_MAX_CEILING = 10
PREVIEW_DEPLOYMENTS_TTL_HOURS = 72
PREVIEW_DEPLOYS_PER_APP_PER_HOUR = 10
PREVIEW_REAP_INTERVAL_SECONDS = 300

# Providers whose Beta real runtimes (serverless containers) may run. Same variable as
# infrastructure-service, which gates its runtime-operation broker independently. Empty: off.
EC2_DATABASES_ENABLED = False
BACKGROUND_JOBS_ENABLED = False
REAL_PROVISIONING_PROVIDERS = frozenset(
    p.strip().lower() for p in os.environ.get("REAL_PROVISIONING_PROVIDERS", "").split(",") if p.strip()
)

SESSION_BROKER_TOKEN = "b" * 40
