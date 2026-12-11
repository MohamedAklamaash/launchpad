import os
from pathlib import Path

from api.common.env.application import app_config
from api.common.env.database import db_config
from shared.flags import flag_default_on
from shared.observability.log_format import build_logging

from core.allowed_hosts_config import get_allowed_hosts

BASE_DIR = Path(__file__).resolve().parent.parent


SECRET_KEY = app_config.django_secret
JWT_SECRET = app_config.jwt_secret

DEBUG = os.environ.get('DEBUG', 'False').lower() == 'true'

ALLOWED_HOSTS = get_allowed_hosts()


INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'api.apps.ApiConfig',
    'rest_framework',
    'drf_spectacular',
]

MIDDLEWARE = [
    'shared.middleware.request_id.RequestIdMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'shared.middleware.internal_auth.InternalAuthMiddleware',
    'shared.middleware.authentication.JWTAuthMiddleware',
]

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'shared.auth.jwt_auth.MiddlewareJWTAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'EXCEPTION_HANDLER': 'api.common.errors.drf_handler.custom_exception_handler',
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}

SPECTACULAR_SETTINGS = {
    'TITLE': 'Payment Service API',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
}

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

AUTH_USER_MODEL = 'api.User'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

INTERNAL_AUTH_EXEMPT_PATHS = [
    "/health",
    "/api/v1/healthz",
    "/api/v1/liveness",
    "/api/v1/readiness",
    "/api/v1/docs/",
    "/api/v1/schema/",
    "/api/v1/payments/webhook/",
    "/api/v1/payments/success/",
    "/api/v1/payments/cancel/",
]
INTERNAL_AUTH_HEADER_NAME = "X-INTERNAL-TOKEN"
INTERNAL_AUTH_TOKEN = app_config.internal_api_token

REDIS_HOST = app_config.redis_host
REDIS_PORT = app_config.redis_port
REDIS_PASSWORD = app_config.redis_password
REDIS_DB = app_config.redis_db

ORGS_ENABLED = flag_default_on(os.environ.get('ORGS_ENABLED'))
SERVICE_NAME = 'payment-service'

LOGGING = build_logging('payment-service', quiet=('pika', 'stripe', 'urllib3'))
