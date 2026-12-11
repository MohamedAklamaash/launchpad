import sys

from api.services.oidc_issuer import (
    SIGNING_KEY_AAD,
    OidcIssuerError,
    generate_private_key_pem,
    parse_private_key,
)
from api.services.provider_onboarding import _credential_keys
from django.core.management.base import BaseCommand, CommandError
from shared.crypto.github_token import seal


class Command(BaseCommand):
    help = (
        "Print one LAUNCHPAD_OIDC_SIGNING_KEYS entry: an RSA private key sealed under "
        "PROVIDER_CREDENTIAL_ENCRYPTION_KEYS. --generate makes a new 3072-bit key; otherwise the PEM "
        "is read from stdin. Prints nothing else, and never the key itself."
    )

    def add_arguments(self, parser):
        parser.add_argument("--generate", action="store_true", help="generate a new key instead of reading stdin")

    def handle(self, *args, **options):
        pem = generate_private_key_pem() if options["generate"] else sys.stdin.read()
        try:
            parse_private_key(pem)
        except OidcIssuerError as e:
            raise CommandError(str(e)) from None
        self.stdout.write(seal(pem, _credential_keys(), aad=SIGNING_KEY_AAD))
