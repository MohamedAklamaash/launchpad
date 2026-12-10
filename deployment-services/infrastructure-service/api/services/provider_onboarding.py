import os

from django.utils import timezone
from shared.crypto.github_token import load_keys, open_token, seal
from shared.mode import is_dev_mode

PROVIDER_CREDENTIAL_AAD = b"launchpad:provider-credential:v1"


def _credential_keys():
    from api.common.envs.application import app_config

    return load_keys(os.environ.get("PROVIDER_CREDENTIAL_ENCRYPTION_KEYS", ""), is_dev=is_dev_mode(app_config.mode))


def seal_provider_credential(secret):
    return seal(secret, _credential_keys(), aad=PROVIDER_CREDENTIAL_AAD)


def open_provider_credential(sealed):
    secret, _ = open_token(sealed, _credential_keys(), aad=PROVIDER_CREDENTIAL_AAD)
    return secret


def claim_provider_onboarding(infra, identity, sealed_credential) -> bool:
    from api.models.infrastructure import Infrastructure

    return bool(
        Infrastructure.objects.filter(id=infra.id, onboarding_token_used_at__isnull=True).update(
            onboarding_token_used_at=timezone.now(),
            provider_identity=identity,
            provider_credential=sealed_credential,
            is_cloud_authenticated=True,
        )
    )
