import logging
import os
import re
from pathlib import Path

from api.common.envs.application import (
    PLATFORM_DNS_ENV_VARS,
    app_config,
    keyless_trust_default,
    required_platform_aws_env_vars,
)
from api.common.envs.database import DatabaseConfig
from api.validators import validate_eks_public_access_cidrs
from core.allowed_hosts_config import get_allowed_hosts
from shared.crypto.github_token import load_keys as load_credential_keys
from shared.flags import flag_default_off, flag_default_on
from shared.k8s.endpoint import allow_private_endpoints as allow_private_k8s_endpoints
from shared.mode import enforce_production_guards, is_dev_mode
from shared.observability.log_format import build_logging


def validate_config():
    if not app_config.django_secret or len(app_config.django_secret) < 50:
        raise ValueError("DJANGO_SECRET must be set and at least 50 characters")
    if not app_config.is_dns_writer:
        if not app_config.jwt_secret or len(app_config.jwt_secret) < 32:
            raise ValueError("JWT_SECRET must be set and at least 32 characters")
        if not app_config.internal_api_token or len(app_config.internal_api_token) < 32:
            raise ValueError("INTERNAL_API_TOKEN must be set and at least 32 characters")

validate_config()
enforce_production_guards(
    "infrastructure-service dns_writer" if app_config.is_dns_writer else "infrastructure-service",
    PLATFORM_DNS_ENV_VARS if app_config.is_dns_writer else required_platform_aws_env_vars(),
    logging.getLogger("core.settings"),
)

BASE_DIR = Path(__file__).resolve().parent.parent


SECRET_KEY = app_config.django_secret
JWT_SECRET = app_config.jwt_secret

DEBUG = os.environ.get('DEBUG', 'False').lower() == 'true'

ALLOWED_HOSTS = get_allowed_hosts()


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
MAX_DATABASES_PER_INFRA = int(os.environ.get('MAX_DATABASES_PER_INFRA', '10'))

RATE_BUDGET_DATABASES_LIMIT = int(os.environ.get('RATE_BUDGET_DATABASES_LIMIT', '60'))
RATE_BUDGET_DATABASES_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_DATABASES_WINDOW_SECONDS', '60'))

RATE_BUDGET_DATABASES_WRITE_LIMIT = int(os.environ.get('RATE_BUDGET_DATABASES_WRITE_LIMIT', '10'))
RATE_BUDGET_DATABASES_WRITE_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_DATABASES_WRITE_WINDOW_SECONDS', '300'))

RATE_BUDGET_EVIDENCE_LIMIT = int(os.environ.get('RATE_BUDGET_EVIDENCE_LIMIT', '10'))
RATE_BUDGET_EVIDENCE_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_EVIDENCE_WINDOW_SECONDS', '300'))

RATE_BUDGET_EXIT_EXPORT_LIMIT = int(os.environ.get('RATE_BUDGET_EXIT_EXPORT_LIMIT', '5'))
RATE_BUDGET_EXIT_EXPORT_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_EXIT_EXPORT_WINDOW_SECONDS', '3600'))
EXIT_EXPORT_PER_INFRA_WINDOW_SECONDS = int(os.environ.get('EXIT_EXPORT_PER_INFRA_WINDOW_SECONDS', '3600'))
EXIT_EXPORT_REAUTH_MAX_AGE_SECONDS = int(os.environ.get('EXIT_EXPORT_REAUTH_MAX_AGE_SECONDS', '600'))
EXIT_EXPORT_UPSTREAM_TIMEOUT_SECONDS = float(os.environ.get('EXIT_EXPORT_UPSTREAM_TIMEOUT_SECONDS', '6'))
EXIT_COMPLETE_DNS_TEARDOWN_TIMEOUT_SECONDS = int(os.environ.get('EXIT_COMPLETE_DNS_TEARDOWN_TIMEOUT_SECONDS', '7'))
RATE_BUDGET_COMPLETE_EXIT_LIMIT = int(os.environ.get('RATE_BUDGET_COMPLETE_EXIT_LIMIT', '5'))
RATE_BUDGET_COMPLETE_EXIT_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_COMPLETE_EXIT_WINDOW_SECONDS', '3600'))

APPLICATION_SERVICE_URL = os.environ.get('APPLICATION_SERVICE_URL', 'http://localhost:8001')

AWS_ENDPOINT_URL = os.environ.get('AWS_ENDPOINT_URL', '')

_platform_principal_arn = os.environ.get('LAUNCHPAD_PLATFORM_PRINCIPAL_ARN')
if app_config.is_dns_writer:
    LAUNCHPAD_PLATFORM_PRINCIPAL_ARN = None
elif _platform_principal_arn:
    LAUNCHPAD_PLATFORM_PRINCIPAL_ARN = _platform_principal_arn
elif is_dev_mode(app_config.mode):
    LAUNCHPAD_PLATFORM_PRINCIPAL_ARN = "arn:aws:iam::000000000000:user/dev-placeholder"
elif keyless_trust_default():
    # Keyless trust: no platform IAM user. external_id infrastructures (if any) report it is missing.
    LAUNCHPAD_PLATFORM_PRINCIPAL_ARN = None
else:
    raise ValueError(
        "LAUNCHPAD_PLATFORM_PRINCIPAL_ARN must be set outside MODE=dev unless Launchpad's OIDC "
        "issuer (keyless trust) is configured — it names the AWS principal customer trust policies "
        "and the evidence-pack live drift check trust, and has no safe default."
    )

if LAUNCHPAD_PLATFORM_PRINCIPAL_ARN is not None and not re.match(
    r'^arn:aws:iam::\d{12}:user/[^/]+$', LAUNCHPAD_PLATFORM_PRINCIPAL_ARN,
):
    raise ValueError(
        "LAUNCHPAD_PLATFORM_PRINCIPAL_ARN must be a user ARN of the form "
        f"arn:aws:iam::<12-digit account>:user/<name>, got {LAUNCHPAD_PLATFORM_PRINCIPAL_ARN!r}."
    )

RATE_BUDGET_COSTS_LIMIT = int(os.environ.get('RATE_BUDGET_COSTS_LIMIT', '20'))
RATE_BUDGET_COSTS_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_COSTS_WINDOW_SECONDS', '60'))

RATE_BUDGET_CUSTOM_DOMAINS_LIMIT = int(os.environ.get('RATE_BUDGET_CUSTOM_DOMAINS_LIMIT', '30'))
RATE_BUDGET_CUSTOM_DOMAINS_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_CUSTOM_DOMAINS_WINDOW_SECONDS', '60'))
MAX_PENDING_CUSTOM_DOMAINS_PER_INFRA = int(os.environ.get('MAX_PENDING_CUSTOM_DOMAINS_PER_INFRA', '20'))

COST_QUERY_MAX_MONTHS = int(os.environ.get('COST_QUERY_MAX_MONTHS', '3'))

# Read-only discovery of what already exists in a connected account (docs/DISCOVERY.md).
RATE_BUDGET_DISCOVERY_LIMIT = int(os.environ.get('RATE_BUDGET_DISCOVERY_LIMIT', '60'))
RATE_BUDGET_DISCOVERY_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_DISCOVERY_WINDOW_SECONDS', '60'))
RATE_BUDGET_DISCOVERY_REFRESH_LIMIT = int(os.environ.get('RATE_BUDGET_DISCOVERY_REFRESH_LIMIT', '6'))
RATE_BUDGET_DISCOVERY_REFRESH_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_DISCOVERY_REFRESH_WINDOW_SECONDS', '300'))
RATE_BUDGET_INVENTORY_ACTION_LIMIT = int(os.environ.get('RATE_BUDGET_INVENTORY_ACTION_LIMIT', '30'))
RATE_BUDGET_INVENTORY_ACTION_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_INVENTORY_ACTION_WINDOW_SECONDS', '60'))
DISCOVERY_CACHE_TTL_SECONDS = int(os.environ.get('DISCOVERY_CACHE_TTL_SECONDS', '300'))
# Below the gateway's 10 s upstream timeout: a read that overruns is reported per section as a timeout.
DISCOVERY_TIMEOUT_SECONDS = float(os.environ.get('DISCOVERY_TIMEOUT_SECONDS', '8'))
DISCOVERY_MAX_REGIONS = int(os.environ.get('DISCOVERY_MAX_REGIONS', '4'))
DISCOVERY_MAX_ITEMS_PER_SECTION = int(os.environ.get('DISCOVERY_MAX_ITEMS_PER_SECTION', '200'))

COST_ESTIMATE_VCPU_HOUR_USD = float(os.environ.get('COST_ESTIMATE_VCPU_HOUR_USD', '0.040478'))
COST_ESTIMATE_GB_HOUR_USD = float(os.environ.get('COST_ESTIMATE_GB_HOUR_USD', '0.004446'))
# Trial mode (api/services/ttl.py): warning emails this many hours before an infrastructure's
# expires_at, and how often the worker checks.
TTL_WARNING_HOURS = tuple(int(h) for h in os.environ.get('TTL_WARNING_HOURS', '24,1').split(',') if h.strip())
TTL_CHECK_INTERVAL_SECONDS = int(os.environ.get('TTL_CHECK_INTERVAL_SECONDS', '300'))
# A failed automatic deletion is retried after this long (never while it waits on a person).
TTL_RETRY_AFTER_HOURS = int(os.environ.get('TTL_RETRY_AFTER_HOURS', '6'))
# Days without a deploy before an infrastructure that costs money shows the idle banner (0 = off).
IDLE_HINT_DAYS = int(os.environ.get('IDLE_HINT_DAYS', '7'))
COST_ESTIMATE_EKS_CONTROL_PLANE_HOUR_USD = float(os.environ.get('COST_ESTIMATE_EKS_CONTROL_PLANE_HOUR_USD', '0.10'))

# Legacy: the platform-owned Route53 zone (infra/platform-dns, the dns-writer process) that
# named every app <slug>.<dns_label>.<PLATFORM_BASE_DOMAIN>. Off by default: app URLs, DNS and
# TLS live in the customer's own cloud account. Only hosts still serving those hostnames set it.
LEGACY_PLATFORM_DNS_ENABLED = os.environ.get('LEGACY_PLATFORM_DNS_ENABLED', 'False').lower() == 'true'

_platform_base_domain = os.environ.get('PLATFORM_BASE_DOMAIN')
if _platform_base_domain:
    PLATFORM_BASE_DOMAIN = _platform_base_domain
elif is_dev_mode(app_config.mode):
    PLATFORM_BASE_DOMAIN = "launchpad.test"
elif LEGACY_PLATFORM_DNS_ENABLED:
    raise ValueError(
        "PLATFORM_BASE_DOMAIN must be set when LEGACY_PLATFORM_DNS_ENABLED=true outside "
        "MODE=dev: it is the platform zone apex and has no safe default."
    )
else:
    PLATFORM_BASE_DOMAIN = None

RESERVED_DOMAIN_SUFFIX = PLATFORM_BASE_DOMAIN

PLATFORM_ROOT_DOMAIN = os.environ.get('PLATFORM_ROOT_DOMAIN') or None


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
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'shared.middleware.internal_auth.InternalAuthMiddleware',
    'shared.middleware.authentication.JWTAuthMiddleware',
]

ROOT_URLCONF = 'core.urls'

APPEND_SLASH=True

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

db_config = DatabaseConfig.from_env()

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

INTERNAL_AUTH_EXEMPT_PATHS = [
    "/health",
    "/api/v1/metrics/",
    "/api/v1/admin/kill-switch/",
    "/api/v1/healthz",
    "/api/v1/liveness",
    "/api/v1/readiness",
    "/api/v1/docs/",
    "/api/v1/schema/",
    "/api/v1/infrastructures/onboarding/callback/",
    "/api/v1/infrastructures/policy-refresh/callback/",
    "/api/v1/infrastructures/consent/callback/",
    "/api/v1/infrastructures/nuke/customer-report/",
    "/api/v1/infrastructures/agents/k8s/poll/",
    "/api/v1/infrastructures/agents/k8s/result/",
    "/api/v1/oidc/openid-configuration/",
    "/api/v1/oidc/jwks/",
]
INTERNAL_AUTH_HEADER_NAME = "X-INTERNAL-TOKEN"
INTERNAL_AUTH_TOKEN = app_config.internal_api_token

REDIS_HOST = app_config.redis_host
REDIS_PORT = app_config.redis_port
REDIS_PASSWORD = app_config.redis_password
REDIS_USERNAME = app_config.redis_username or None
REDIS_DB = app_config.redis_db

EKS_ENABLED = os.environ.get('EKS_ENABLED', 'False').lower() == 'true'
# VM (plain Docker host) compute: ec2 / gce / azure_vm. Always on in demo mode. Outside demo
# mode it needs this flag and a provider that provisions it for real (provisions_for_real).
VM_ENABLED = os.environ.get('VM_ENABLED', 'False').lower() == 'true'
# Managed databases on EC2 (Docker host) infrastructures (docs/EC2_DATABASES.md): mock-verified only, off
# until a real-account run passes. Gates creating one; databases that already exist keep rendering.
EC2_DATABASES_ENABLED = os.environ.get('EC2_DATABASES_ENABLED', 'False').lower() == 'true'
# Background workers and cron jobs as app kinds (docs/BACKGROUND_JOBS.md). Same value in application- and
# infrastructure-service; off is the one-line rollback and leaves every existing web app untouched.
BACKGROUND_JOBS_ENABLED = os.environ.get('BACKGROUND_JOBS_ENABLED', 'False').lower() == 'true'

# Per-pull-request preview deployments (application-service enforces; this service only reports it in
# /capabilities). Must equal application-service's value. Off by default.
PREVIEW_DEPLOYMENTS_ENABLED = os.environ.get('PREVIEW_DEPLOYMENTS_ENABLED', 'False').lower() == 'true'

# GitLab and Bitbucket repositories next to GitHub (docs/SOURCE_PROVIDERS.md). Same value in both Django services.
SOURCE_PROVIDERS_ENABLED = os.environ.get('SOURCE_PROVIDERS_ENABLED', 'False').lower() == 'true'
FIX_PULL_REQUESTS_ENABLED = os.environ.get('FIX_PULL_REQUESTS_ENABLED', 'False').lower() == 'true'

# GCP/Azure (Beta) Terraform provisioning has never run against a real account.
# Off unless a provider id is listed here, e.g. REAL_PROVISIONING_PROVIDERS=azure.
# The image the in-account CodeBuild project builds with (infra/aws/modules/build var.build_image).
# Empty keeps the module default (CodeBuild's standard image); an emulator lane sets its own.
CODEBUILD_BUILD_IMAGE = os.environ.get("CODEBUILD_BUILD_IMAGE", "").strip()

REAL_PROVISIONING_PROVIDERS = frozenset(
    p.strip().lower() for p in os.environ.get("REAL_PROVISIONING_PROVIDERS", "").split(",") if p.strip()
)
DEMO_MODE = is_dev_mode(app_config.mode)
EKS_PUBLIC_ACCESS_CIDRS = [
    c.strip() for c in os.environ.get('EKS_PUBLIC_ACCESS_CIDRS', '').split(',') if c.strip()
]
if EKS_ENABLED and not is_dev_mode(app_config.mode):
    try:
        validate_eks_public_access_cidrs(EKS_PUBLIC_ACCESS_CIDRS)
    except ValueError as exc:
        raise ValueError(
            f"EKS_ENABLED=true requires a valid EKS_PUBLIC_ACCESS_CIDRS (got "
            f"{os.environ.get('EKS_PUBLIC_ACCESS_CIDRS', '')!r}): {exc}"
        ) from exc

# A real Beta path stores a sealed customer credential (Azure client secret, bring-your-own
# Kubernetes token), so listing any provider outside MODE=dev needs PROVIDER_CREDENTIAL_ENCRYPTION_KEYS.
if REAL_PROVISIONING_PROVIDERS and not is_dev_mode(app_config.mode):
    load_credential_keys(os.environ.get("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", ""), is_dev=False)
allow_private_k8s_endpoints()

# Where Entra sends the admin after consent: this service's public consent callback, registered as
# a redirect URI on Launchpad's Azure app. Its origin is also the dashboard origin.
AZURE_CONSENT_REDIRECT_URI = os.environ.get("AZURE_CONSENT_REDIRECT_URI", "").strip()
# Which trust new Azure infrastructures get: web_identity (default; the customer's app trusts Launchpad's
# OIDC issuer through a federated credential, nothing stored), consent (Launchpad's multi-tenant app) or
# client_secret (rollback). Each falls back to the next when its prerequisite is missing: web_identity
# needs LAUNCHPAD_OIDC_*, consent needs AZURE_PLATFORM_* and AZURE_CONSENT_REDIRECT_URI.
AZURE_DEFAULT_TRUST_MODE = os.environ.get("AZURE_DEFAULT_TRUST_MODE", "web_identity").strip().lower()
if AZURE_DEFAULT_TRUST_MODE not in ("web_identity", "consent", "client_secret"):
    raise ValueError("AZURE_DEFAULT_TRUST_MODE must be web_identity, consent or client_secret")
# Which trust new AWS infrastructures get once Launchpad's OIDC issuer is configured: web_identity
# (default, keyless) or external_id (rollback: AssumeRole with the platform IAM user's keys).
AWS_DEFAULT_TRUST_MODE = os.environ.get("AWS_DEFAULT_TRUST_MODE", "web_identity").strip().lower()
if AWS_DEFAULT_TRUST_MODE not in ("web_identity", "external_id"):
    raise ValueError("AWS_DEFAULT_TRUST_MODE must be web_identity or external_id")

# Launchpad's multi-tenant Azure app (consent onboarding, Beta). Optional: unset keeps the
# per-customer client secret. When set outside MODE=dev, a bad id or unreadable certificate is a
# startup error rather than a failed onboarding later.
if (os.environ.get("AZURE_PLATFORM_CLIENT_ID") or os.environ.get("AZURE_PLATFORM_CERTIFICATE")) \
        and not is_dev_mode(app_config.mode):
    from api.cloud_providers.azure import platform_identity as _azure_platform_identity

    _azure_platform_identity.client_id()
    _azure_platform_identity.certificate()

# Launchpad's own OIDC issuer (keyless trust; api/services/oidc_issuer.py). Optional: unset keeps
# AWS on AssumeRole + ExternalId with platform keys. Set outside MODE=dev, a bad issuer URL or an
# unreadable signing key is a startup error rather than a failed onboarding later.
if not is_dev_mode(app_config.mode):
    from api.services import oidc_issuer as _oidc_issuer

    _oidc_issuer.validate_configuration()

CFN_ONBOARDING_ENABLED = os.environ.get('CFN_ONBOARDING_ENABLED', 'False').lower() == 'true'

RATE_BUDGET_CFN_ONBOARDING_LIMIT = int(os.environ.get('RATE_BUDGET_CFN_ONBOARDING_LIMIT', '10'))
RATE_BUDGET_CFN_ONBOARDING_WINDOW_SECONDS = int(os.environ.get('RATE_BUDGET_CFN_ONBOARDING_WINDOW_SECONDS', '300'))

ORGS_ENABLED = flag_default_on(os.environ.get('ORGS_ENABLED'))
API_TOKENS_ENABLED = flag_default_off(os.environ.get('API_TOKENS_ENABLED'))
AUTH_SERVICE_URL = os.environ.get('AUTH_SERVICE_URL', 'http://auth-service:5001')
SERVICE_NAME = 'infrastructure-service'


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
    'TITLE': 'Infrastructure Service API',
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
}

LOG_DIR = os.path.join(os.path.dirname(BASE_DIR), 'logs', 'infrastructure-service')
os.makedirs(LOG_DIR, exist_ok=True)

LOGGING = build_logging('infrastructure-service', LOG_DIR, quiet=('botocore', 'urllib3', 'kubernetes', 'pika'))

# Second secret for the internal session-credentials broker (keyless AWS trust): held only by
# application-service and infrastructure-service, unlike INTERNAL_API_TOKEN. Unset: the broker
# refuses, so keyless infrastructures cannot be reached from application-service.
SESSION_BROKER_TOKEN = os.environ.get("SESSION_BROKER_TOKEN", "").strip()

# Bring-your-own Kubernetes in agent mode (api/cloud_providers/byo/agent.py): how long a poll from the
# in-cluster agent blocks (keep it under the gateway's 10 s proxy timeout), how long a command may take,
# after how long without a poll the agent counts as offline, how long provisioning waits for a freshly
# installed agent's first poll, and the image the connect script installs.
BYO_AGENT_POLL_WAIT_SECONDS = int(os.environ.get("BYO_AGENT_POLL_WAIT_SECONDS", "8"))
BYO_AGENT_COMMAND_TIMEOUT_SECONDS = int(os.environ.get("BYO_AGENT_COMMAND_TIMEOUT_SECONDS", "60"))
BYO_AGENT_OFFLINE_AFTER_SECONDS = int(os.environ.get("BYO_AGENT_OFFLINE_AFTER_SECONDS", "90"))
BYO_AGENT_CONNECT_WAIT_SECONDS = int(os.environ.get("BYO_AGENT_CONNECT_WAIT_SECONDS", "300"))
BYO_AGENT_IMAGE = os.environ.get("BYO_AGENT_IMAGE", "mohamedaklamaash/launchpad-k8s-agent:latest").strip()
