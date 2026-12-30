"""Minimal Django settings for running pytest against the infrastructure-service.

Uses an in-memory SQLite DB so model tables can be created without a live Postgres
instance, and skips production middleware that would require Redis/RabbitMQ.
"""
import os

# Stub the env vars validate_config() requires. These are NOT real secrets.
os.environ.setdefault("DJANGO_SECRET", "x" * 60)
os.environ.setdefault("JWT_SECRET", "x" * 40)
# AppConfig.ready() would otherwise start consumer threads that retry forever through the
# global time.sleep, so any test patching it sees them as thousands of calls.
os.environ["AMQP_CONSUMERS_ENABLED"] = "false"
os.environ.setdefault("DJANGO_PORT", "8002")
os.environ.setdefault("INTERNAL_API_TOKEN", "x" * 40)
# Deliberately unroutable (port 1 is never a broker) — ApplicationConfig.from_env()
# defaults RABBITMQ_URL to the real local broker address when unset, which is exactly how
# a test suite that forgets to mock the producer ends up publishing for real. Defense in
# depth alongside the root conftest.py `no_real_broker` fixture (patches
# ResilientPikaProducer.connect/publish for every test) and that class's own pytest guard
# in shared/resilience/amqp.py. Assigned outright, not setdefault: a developer with
# RABBITMQ_URL exported in their shell (pointing at their real local broker, exactly the
# failure mode this guards against) must not be able to leak it in.
os.environ["RABBITMQ_URL"] = "amqp://guest:guest@127.0.0.1:1/"
os.environ.setdefault("AWS_ACCESS_KEY_ID", "test")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "test")
os.environ.setdefault("DATABASE_USER_NAME", "test")
os.environ.setdefault("DATABASE_PASSWORD", "test")
os.environ.setdefault("DATABASE_HOST", "localhost")
os.environ.setdefault("DATABASE_PORT", "5432")
os.environ.setdefault("DATABASE_NAME", "test")
os.environ.setdefault("INFRASTRUCTURE_DB_URL", "postgres://test:test@localhost/test")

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
# A live server in the test process (the kind lane's agent half) serves requests on several threads.
# pytest-django hands every one of them the single in-memory connection, so two overlapping
# transaction.atomic() blocks interleave their savepoints ("no such savepoint"). A file test database
# gives each thread its own connection; the lane sets this, nothing else does.
if os.environ.get("LAUNCHPAD_TEST_DB_FILE"):
    DATABASES["default"]["TEST"] = {"NAME": os.environ["LAUNCHPAD_TEST_DB_FILE"]}
    DATABASES["default"]["OPTIONS"] = {"timeout": 30}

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

EKS_ENABLED = os.environ.get("EKS_ENABLED", "False").lower() == "true"

# GCP/Azure (Beta) Terraform provisioning has never run against a real account.
# Off unless a provider id is listed here, e.g. REAL_PROVISIONING_PROVIDERS=azure.
EC2_DATABASES_ENABLED = False
BACKGROUND_JOBS_ENABLED = False
REAL_PROVISIONING_PROVIDERS = frozenset(
    p.strip().lower() for p in os.environ.get("REAL_PROVISIONING_PROVIDERS", "").split(",") if p.strip()
)
EKS_PUBLIC_ACCESS_CIDRS = [
    c.strip() for c in os.environ.get("EKS_PUBLIC_ACCESS_CIDRS", "").split(",") if c.strip()
]

CFN_ONBOARDING_ENABLED = os.environ.get("CFN_ONBOARDING_ENABLED", "False").lower() == "true"
RATE_BUDGET_CFN_ONBOARDING_LIMIT = 10
RATE_BUDGET_CFN_ONBOARDING_WINDOW_SECONDS = 300

ORGS_ENABLED = False
SERVICE_NAME = "infrastructure-service"

LOGGING_CONFIG = None

DATABASE_ENGINE_VERSIONS = {
    "postgres": ("17", "16", "15"),
    "mysql": ("8.4", "8.0"),
    "redis": ("7.1",),
    "docdb": ("5.0.0",),
}
DATABASE_INSTANCE_CLASSES = {
    "postgres": ("db.t3.micro", "db.t3.small", "db.t3.medium", "db.r6g.large"),
    "mysql": ("db.t3.micro", "db.t3.small", "db.t3.medium", "db.r6g.large"),
    "redis": ("cache.t3.micro", "cache.t3.small", "cache.t3.medium", "cache.r6g.large"),
    "docdb": ("db.t3.medium", "db.r6g.large"),
}
DATABASE_MIN_STORAGE_GB = 20
DATABASE_MAX_STORAGE_GB = 1000
MAX_DATABASES_PER_INFRA = 10
RATE_BUDGET_DATABASES_LIMIT = 60
RATE_BUDGET_DATABASES_WINDOW_SECONDS = 60
RATE_BUDGET_DATABASES_WRITE_LIMIT = 10
RATE_BUDGET_DATABASES_WRITE_WINDOW_SECONDS = 300
RATE_BUDGET_EVIDENCE_LIMIT = 10
RATE_BUDGET_EVIDENCE_WINDOW_SECONDS = 300
RATE_BUDGET_EXIT_EXPORT_LIMIT = 5
RATE_BUDGET_EXIT_EXPORT_WINDOW_SECONDS = 3600
EXIT_EXPORT_PER_INFRA_WINDOW_SECONDS = 3600
EXIT_EXPORT_REAUTH_MAX_AGE_SECONDS = 600
EXIT_EXPORT_UPSTREAM_TIMEOUT_SECONDS = 6
EXIT_COMPLETE_DNS_TEARDOWN_TIMEOUT_SECONDS = 7
RATE_BUDGET_COMPLETE_EXIT_LIMIT = 5
RATE_BUDGET_COMPLETE_EXIT_WINDOW_SECONDS = 3600
APPLICATION_SERVICE_URL = "http://localhost:8001"
AWS_ENDPOINT_URL = ""
LAUNCHPAD_PLATFORM_PRINCIPAL_ARN = "arn:aws:iam::210987654321:user/launchpad-platform"
RATE_BUDGET_COSTS_LIMIT = 20
RATE_BUDGET_COSTS_WINDOW_SECONDS = 60
RATE_BUDGET_DISCOVERY_LIMIT = 60
RATE_BUDGET_DISCOVERY_WINDOW_SECONDS = 60
RATE_BUDGET_DISCOVERY_REFRESH_LIMIT = 6
RATE_BUDGET_DISCOVERY_REFRESH_WINDOW_SECONDS = 300
RATE_BUDGET_INVENTORY_ACTION_LIMIT = 30
RATE_BUDGET_INVENTORY_ACTION_WINDOW_SECONDS = 60
DISCOVERY_CACHE_TTL_SECONDS = 300
DISCOVERY_TIMEOUT_SECONDS = 8.0
DISCOVERY_MAX_REGIONS = 4
DISCOVERY_MAX_ITEMS_PER_SECTION = 200
COST_QUERY_MAX_MONTHS = 3
COST_ESTIMATE_VCPU_HOUR_USD = 0.040478
COST_ESTIMATE_GB_HOUR_USD = 0.004446
COST_ESTIMATE_EKS_CONTROL_PLANE_HOUR_USD = 0.10
# The legacy platform zone keeps its own suite; tests of the default (off) path override it.
LEGACY_PLATFORM_DNS_ENABLED = True
PLATFORM_BASE_DOMAIN = "launchpad.app"
RESERVED_DOMAIN_SUFFIX = PLATFORM_BASE_DOMAIN
PLATFORM_ROOT_DOMAIN = None
RATE_BUDGET_CUSTOM_DOMAINS_LIMIT = 30
RATE_BUDGET_CUSTOM_DOMAINS_WINDOW_SECONDS = 60
MAX_PENDING_CUSTOM_DOMAINS_PER_INFRA = 20

SESSION_BROKER_TOKEN = "b" * 40
