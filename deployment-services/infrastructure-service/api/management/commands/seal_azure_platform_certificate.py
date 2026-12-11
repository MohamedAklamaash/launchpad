import sys

from api.cloud_providers.azure.platform_identity import (
    PLATFORM_CERTIFICATE_AAD,
    PlatformIdentityError,
    parse_pem,
)
from api.services.provider_onboarding import _credential_keys
from django.core.management.base import BaseCommand, CommandError
from shared.crypto.github_token import seal


class Command(BaseCommand):
    help = (
        "Read Launchpad's Azure app PEM (private key + certificate) on stdin and print the value for "
        "AZURE_PLATFORM_CERTIFICATE, sealed under PROVIDER_CREDENTIAL_ENCRYPTION_KEYS. Prints nothing else."
    )

    def handle(self, *args, **options):
        pem = sys.stdin.read()
        try:
            parse_pem(pem)
        except PlatformIdentityError as e:
            raise CommandError(str(e)) from None
        self.stdout.write(seal(pem, _credential_keys(), aad=PLATFORM_CERTIFICATE_AAD))
