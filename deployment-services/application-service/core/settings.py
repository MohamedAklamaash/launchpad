import logging
import os
from pathlib import Path

from api.common.envs.application import (
    PLATFORM_AWS_ENV_VARS,
    app_config,
    legacy_platform_builder_enabled,
)
from api.common.envs.database import db_config
from shared.flags import flag_default_off, flag_default_on
from shared.mode import enforce_production_guards, is_dev_mode
from shared.observability.log_format import build_logging
from shared.sse.process_slots import default_stream_cap

from core.allowed_hosts_config import get_allowed_hosts


def validate_config():
    if not app_config.django_secret or len(app_config.django_secret) < 50:
        raise ValueError("DJANGO_SECRET must be set and at least 50 characters")
    if not app_config.jwt_secret or len(app_config.jwt_secret) < 32:
        raise ValueError("JWT_SECRET must be set and at least 32 characters")
    if not app_config.internal_api_token or len(app_config.internal_api_token) < 32:
        raise ValueError("INTERNAL_API_TOKEN must be set and at least 32 characters")
    if not is_dev_mode(app_config.mode):
        cursor_secret = os.environ.get("RUNTIME_LOGS_CURSOR_SECRET", "")
        if not cursor_secret or len(cursor_secret) < 32:
            raise ValueError("RUNTIME_LOGS_CURSOR_SECRET must be set and at least 32 characters outside dev mode")

validate_config()
enforce_production_guards("application-service", PLATFORM_AWS_ENV_VARS, logging.getLogger("core.settings"))

BASE_DIR = Path(__file__).resolve().parent.parent


SECRET_KEY = app_config.django_secret
JWT_SECRET = app_config.jwt_secret

DEBUG = os.environ.get('DEBUG', 'False').lower() == 'true'

if DEBUG and not is_dev_mode(app_config.mode):
    raise ValueError("DEBUG must not be enabled outside dev mode")

ALLOWED_HOSTS = get_allowed_hosts()


INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'api',
    'rest_framework',
    'drf_spectacular',
]

MIDDLEWARE = [
    'shared.middleware.request_id.RequestIdMiddleware',
    'shared.middleware.error_handler.ErrorHandlerMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'shared.middleware.internal_auth.InternalAuthMiddleware',
    'shared.middleware.authentication.JWTAuthMiddleware',
    'api.middleware.user_verification.UserVerificationMiddleware'
]

CSRF_TRUSTED_ORIGINS = os.environ.get('CSRF_TRUSTED_ORIGINS', 'http://localhost:3000').split(',')
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SECURE = not DEBUG

ROOT_URLCONF = 'core.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'core.wsgi.application'

AUTH_USER_MODEL = "api.User"

INTERNAL_AUTH_TOKEN=app_config.internal_api_token

INTERNAL_AUTH_EXEMPT_PATHS = [
    "/health",
    "/api/v1/metrics/",
    "/api/v1/healthz",
    "/api/v1/liveness",
    "/api/v1/readiness",
    "/api/v1/docs/",
    "/api/v1/schema/",
]
INTERNAL_AUTH_EXEMPT_PREFIXES = [
    "/api/v1/webhooks/",
    # The in-cluster builder's init container fetches a build's source once, by single-use token.
    "/api/v1/builds/context/",
]
INTERNAL_AUTH_HEADER_NAME = "X-INTERNAL-TOKEN"
INTERNAL_AUTH_TOKEN = app_config.internal_api_token

REDIS_HOST = app_config.redis_host
REDIS_PORT = int(app_config.redis_port)
REDIS_PASSWORD = app_config.redis_password
REDIS_DB = int(app_config.redis_db)

RATE_BUDGET_RUNTIME_LOGS_LIMIT = int(os.environ.get('RATE_BUDGET_RUNTIME_LOGS_LIMIT', '30'))
RATE_BUDGET_RUNTIME_LOGS_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_RUNTIME_LOGS_WINDOW_SECONDS', '60'))

RATE_BUDGET_BUILD_LOGS_LIMIT = int(os.environ.get('RATE_BUDGET_BUILD_LOGS_LIMIT', '40'))
RATE_BUDGET_BUILD_LOGS_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_BUILD_LOGS_WINDOW_SECONDS', '60'))

RATE_BUDGET_APP_METRICS_LIMIT = int(os.environ.get('RATE_BUDGET_APP_METRICS_LIMIT', '60'))
RATE_BUDGET_APP_METRICS_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_APP_METRICS_WINDOW_SECONDS', '60'))

RUNTIME_LOGS_CURSOR_SECRET = os.environ.get('RUNTIME_LOGS_CURSOR_SECRET') or (
    "dev-only-runtime-logs-cursor-secret-not-for-prod" if is_dev_mode(app_config.mode) else ""
)

LOG_STREAM_MAX_CONCURRENT_PER_USER = int(os.environ.get('LOG_STREAM_MAX_CONCURRENT_PER_USER', '3'))
LOG_STREAM_MAX_DURATION_SECONDS = int(os.environ.get('LOG_STREAM_MAX_DURATION_SECONDS', '600'))
LOG_STREAM_TICK_SECONDS = float(os.environ.get('LOG_STREAM_TICK_SECONDS', '2'))
LOG_STREAM_HEARTBEAT_SECONDS = int(os.environ.get('LOG_STREAM_HEARTBEAT_SECONDS', '15'))
LOG_STREAM_MAX_PER_PROCESS = int(os.environ.get(
    'LOG_STREAM_MAX_PER_PROCESS',
    str(default_stream_cap(int(os.environ.get('GUNICORN_THREADS', '8')))),
))
LOG_STREAM_MAX_GLOBAL = int(os.environ.get('LOG_STREAM_MAX_GLOBAL', '40'))
LOG_STREAM_AUTHZ_RECHECK_SECONDS = int(os.environ.get('LOG_STREAM_AUTHZ_RECHECK_SECONDS', '30'))

def _origin_only(raw: str) -> str:
    from urllib.parse import urlparse
    parsed = urlparse(raw.strip())
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return raw.strip().rstrip("/")

PUBLIC_GATEWAY_URL = _origin_only(os.environ.get("PUBLIC_GATEWAY_URL", "http://localhost:8000"))
# In-cluster image builds on a Kubernetes cluster the customer brings (api/builds/k8s_buildkit.py):
# the API base the build pod fetches its source context from (default: PUBLIC_GATEWAY_URL/api), and
# the images it runs (override both to mirrors on an air-gapped cluster).
BUILD_CONTEXT_PUBLIC_URL = os.environ.get("BUILD_CONTEXT_PUBLIC_URL", "").strip()
BUILDKIT_IMAGE = os.environ.get("BUILDKIT_IMAGE", "").strip()
BUILD_FETCH_IMAGE = os.environ.get("BUILD_FETCH_IMAGE", "").strip()

DJANGO_PORT = app_config.django_port


from shared.resilience import get_db_pool_config

DATABASES = {
    "default": get_db_pool_config(db_config)
}


AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_TZ = True


STATIC_URL = 'static/'


DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'shared.auth.jwt_auth.MiddlewareJWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'EXCEPTION_HANDLER': 'shared.errors.drf_handler.custom_exception_handler',
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'Application Service API',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
}

LOG_DIR = os.path.join(os.path.dirname(BASE_DIR), 'logs', 'application-service')
os.makedirs(LOG_DIR, exist_ok=True)

LOGGING = build_logging('application-service', LOG_DIR, quiet=('botocore', 'urllib3', 'kubernetes', 'pika'))

EKS_MAX_APP_CPU = float(os.environ.get('EKS_MAX_APP_CPU', '64'))
EKS_MAX_APP_MEMORY = float(os.environ.get('EKS_MAX_APP_MEMORY', '256'))

# Legacy platform-owned zone (<slug>.<dns_label>.<PLATFORM_BASE_DOMAIN> host URLs). Off by
# default: without it every app URL comes from the customer's own account. Same flag as
# infrastructure-service.
LEGACY_PLATFORM_DNS_ENABLED = os.environ.get('LEGACY_PLATFORM_DNS_ENABLED', 'False').lower() == 'true'
PLATFORM_BASE_DOMAIN = (os.environ.get('PLATFORM_BASE_DOMAIN') or None) if LEGACY_PLATFORM_DNS_ENABLED else None

MAX_SNI_CERTIFICATES_PER_LISTENER = int(os.environ.get('MAX_SNI_CERTIFICATES_PER_LISTENER', '24'))

INFRASTRUCTURE_SERVICE_URL = os.environ.get('INFRASTRUCTURE_SERVICE_URL', 'http://localhost:8002')

EKS_HOST_MODE_ENABLED = os.environ.get('EKS_HOST_MODE_ENABLED', 'True').lower() == 'true'

# Providers whose Beta real runtimes (serverless containers) may run. Same variable as
# infrastructure-service, which gates its runtime-operation broker independently. Empty: off.
EC2_DATABASES_ENABLED = os.environ.get('EC2_DATABASES_ENABLED', 'False').lower() == 'true'
# Background workers and cron jobs as app kinds (docs/BACKGROUND_JOBS.md). Same value in application- and
# infrastructure-service; off is the one-line rollback and leaves every existing web app untouched.
BACKGROUND_JOBS_ENABLED = os.environ.get('BACKGROUND_JOBS_ENABLED', 'False').lower() == 'true'
REAL_PROVISIONING_PROVIDERS = frozenset(
    p.strip().lower() for p in os.environ.get("REAL_PROVISIONING_PROVIDERS", "").split(",") if p.strip()
)

ORGS_ENABLED = flag_default_on(os.environ.get('ORGS_ENABLED'))
API_TOKENS_ENABLED = flag_default_off(os.environ.get('API_TOKENS_ENABLED'))
AUTH_SERVICE_URL = os.environ.get('AUTH_SERVICE_URL', 'http://auth-service:5001')
SERVICE_NAME = 'application-service'

from api.common.envs_encryption import load_keys as _load_envs_encryption_keys

APP_ENVS_ENCRYPTION_KEYS = _load_envs_encryption_keys(
    os.environ.get('APP_ENVS_ENCRYPTION_KEYS', ''), is_dev_mode(app_config.mode),
)

from shared.crypto.github_token import load_keys as _load_github_token_keys

GITHUB_TOKEN_ENCRYPTION_KEYS = _load_github_token_keys(
    os.environ.get('GITHUB_TOKEN_ENCRYPTION_KEYS', ''), is_dev_mode(app_config.mode),
)

PLATFORM_BUILDER_LAUNCHER_ROLE_ARN = os.environ.get('PLATFORM_BUILDER_LAUNCHER_ROLE_ARN', '')
PLATFORM_BUILDER_CLUSTER = os.environ.get('PLATFORM_BUILDER_CLUSTER', '')
PLATFORM_BUILDER_TASK_DEFINITION = os.environ.get('PLATFORM_BUILDER_TASK_DEFINITION', '')
PLATFORM_BUILDER_SUBNET_IDS = os.environ.get('PLATFORM_BUILDER_SUBNET_IDS', '')
PLATFORM_BUILDER_SECURITY_GROUP_ID = os.environ.get('PLATFORM_BUILDER_SECURITY_GROUP_ID', '')
PLATFORM_BUILDER_LOG_GROUP = os.environ.get('PLATFORM_BUILDER_LOG_GROUP', '')
PLATFORM_BUILDER_BUILD_TIMEOUT_SECONDS = int(os.environ.get('PLATFORM_BUILDER_BUILD_TIMEOUT_SECONDS', '1800'))

# One timeout for every builder (in-account or legacy); the old name is still honoured.
BUILD_TIMEOUT_SECONDS = int(
    os.environ.get('BUILD_TIMEOUT_SECONDS') or os.environ.get('PLATFORM_BUILDER_BUILD_TIMEOUT_SECONDS') or '1800'
)
# Kaniko on Launchpad's own Fargate cluster. Off by default: images build in the customer's
# account (api/builds). Turning it on needs every PLATFORM_BUILDER_* value and platform AWS keys.
LEGACY_PLATFORM_BUILDER_ENABLED = legacy_platform_builder_enabled()

PLATFORM_BUILD_MAX_CONCURRENT_PER_INFRA = int(os.environ.get('PLATFORM_BUILD_MAX_CONCURRENT_PER_INFRA', '2'))
PLATFORM_BUILD_MAX_PER_USER_PER_HOUR = int(os.environ.get('PLATFORM_BUILD_MAX_PER_USER_PER_HOUR', '20'))
PLATFORM_BUILD_MAX_PER_ORG_PER_HOUR = int(os.environ.get('PLATFORM_BUILD_MAX_PER_ORG_PER_HOUR', '40'))
DEPLOY_QUOTA_PER_USER_PER_HOUR = int(os.environ.get('DEPLOY_QUOTA_PER_USER_PER_HOUR', '30'))
DEPLOY_QUOTA_PER_ORG_PER_HOUR = int(os.environ.get('DEPLOY_QUOTA_PER_ORG_PER_HOUR', '60'))

# Per-pull-request preview deployments: off until the operator turns it on, then opt-in per application.
# Every preview is a real, billed deployment in the customer's account, so each is bounded: a cap per
# application, a TTL, and an hourly deploy limit per application on top of the build/deploy quotas.
PREVIEW_DEPLOYMENTS_ENABLED = os.environ.get('PREVIEW_DEPLOYMENTS_ENABLED', 'False').lower() == 'true'

# GitLab and Bitbucket repositories next to GitHub (docs/SOURCE_PROVIDERS.md). Same value in both Django services.
SOURCE_PROVIDERS_ENABLED = os.environ.get('SOURCE_PROVIDERS_ENABLED', 'False').lower() == 'true'
# Pull requests Launchpad raises in the user's own repository to fix a build problem (docs/SOURCE_PROVIDERS.md).
# Same value in both Django services; off until an operator turns it on.
FIX_PULL_REQUESTS_ENABLED = os.environ.get('FIX_PULL_REQUESTS_ENABLED', 'False').lower() == 'true'
FIX_PULL_REQUESTS_PER_USER_PER_HOUR = int(os.environ.get('FIX_PULL_REQUESTS_PER_USER_PER_HOUR', '10'))
PREVIEW_DEPLOYMENTS_MAX_CEILING = int(os.environ.get('PREVIEW_DEPLOYMENTS_MAX_CEILING', '10'))
PREVIEW_DEPLOYMENTS_TTL_HOURS = int(os.environ.get('PREVIEW_DEPLOYMENTS_TTL_HOURS', '72'))
PREVIEW_DEPLOYS_PER_APP_PER_HOUR = int(os.environ.get('PREVIEW_DEPLOYS_PER_APP_PER_HOUR', '10'))
PREVIEW_REAP_INTERVAL_SECONDS = int(os.environ.get('PREVIEW_REAP_INTERVAL_SECONDS', '300'))

# Second secret for the internal session-credentials broker (keyless AWS trust): held only by
# application-service and infrastructure-service, unlike INTERNAL_API_TOKEN. Unset: the broker
# refuses, so keyless infrastructures cannot be reached from application-service.
SESSION_BROKER_TOKEN = os.environ.get("SESSION_BROKER_TOKEN", "").strip()
