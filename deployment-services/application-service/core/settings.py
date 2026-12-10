import logging
import os
from pathlib import Path

from api.common.envs.application import PLATFORM_AWS_ENV_VARS, app_config
from api.common.envs.database import db_config
from shared.flags import flag_default_on
from shared.mode import enforce_production_guards, is_dev_mode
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

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {process:d} {thread:d} {message}',
            'style': '{',
        },
        'json': {
            '()': 'pythonjsonlogger.jsonlogger.JsonFormatter',
            'format': '%(asctime)s %(name)s %(levelname)s %(message)s'
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'file': {
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(LOG_DIR, 'app.log'),
            'maxBytes': 10485760,
            'backupCount': 5,
            'formatter': 'json',
        },
    },
    'root': {
        'handlers': ['console', 'file'],
        'level': 'INFO',
    },
    'loggers': {
        'django': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
        'api': {
            'handlers': ['console', 'file'],
            'level': 'INFO',
            'propagate': False,
        },
        'botocore': {'handlers': ['console', 'file'], 'level': 'WARNING', 'propagate': False},
        'urllib3': {'handlers': ['console', 'file'], 'level': 'WARNING', 'propagate': False},
        'kubernetes': {'handlers': ['console', 'file'], 'level': 'WARNING', 'propagate': False},
    },
}

EKS_MAX_APP_CPU = float(os.environ.get('EKS_MAX_APP_CPU', '64'))
EKS_MAX_APP_MEMORY = float(os.environ.get('EKS_MAX_APP_MEMORY', '256'))

PLATFORM_BASE_DOMAIN = os.environ.get('PLATFORM_BASE_DOMAIN') or None

MAX_SNI_CERTIFICATES_PER_LISTENER = int(os.environ.get('MAX_SNI_CERTIFICATES_PER_LISTENER', '24'))

INFRASTRUCTURE_SERVICE_URL = os.environ.get('INFRASTRUCTURE_SERVICE_URL', 'http://localhost:8002')

EKS_HOST_MODE_ENABLED = os.environ.get('EKS_HOST_MODE_ENABLED', 'True').lower() == 'true'

# Providers whose Preview real runtimes (serverless containers) may run. Same variable as
# infrastructure-service, which gates its runtime-operation broker independently. Empty: off.
REAL_PROVISIONING_PROVIDERS = frozenset(
    p.strip().lower() for p in os.environ.get("REAL_PROVISIONING_PROVIDERS", "").split(",") if p.strip()
)

ORGS_ENABLED = flag_default_on(os.environ.get('ORGS_ENABLED'))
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

PLATFORM_BUILD_MAX_CONCURRENT_PER_INFRA = int(os.environ.get('PLATFORM_BUILD_MAX_CONCURRENT_PER_INFRA', '2'))
PLATFORM_BUILD_MAX_PER_USER_PER_HOUR = int(os.environ.get('PLATFORM_BUILD_MAX_PER_USER_PER_HOUR', '20'))
PLATFORM_BUILD_MAX_PER_ORG_PER_HOUR = int(os.environ.get('PLATFORM_BUILD_MAX_PER_ORG_PER_HOUR', '40'))
DEPLOY_QUOTA_PER_USER_PER_HOUR = int(os.environ.get('DEPLOY_QUOTA_PER_USER_PER_HOUR', '30'))
DEPLOY_QUOTA_PER_ORG_PER_HOUR = int(os.environ.get('DEPLOY_QUOTA_PER_ORG_PER_HOUR', '60'))
