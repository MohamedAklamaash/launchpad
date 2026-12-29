import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, models, transaction
from django.utils import timezone
from shared.enums.cloud_provider import CloudProvider
from shared.enums.orchestrator import ComputeType, OnboardingMethod
from shared.utils.uuid import uuid7_pk

from .reserved_dns_label import ReservedDnsLabel

ONBOARDING_TOKEN_TTL = timedelta(hours=24)

DNS_LABEL_MINT_MAX_ATTEMPTS = 5


class DnsLabelMintExhausted(Exception):
    pass


class Infrastructure(models.Model):
    id = models.UUIDField(
        primary_key=True,
        default=uuid7_pk,
        editable=False,
    )
    name = models.CharField(max_length=255)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='infrastructures',
    )
    cloud_provider = models.CharField(
        max_length=30,
        choices = CloudProvider.choices
    )
    compute_type = models.CharField(
        max_length=30,
        choices=ComputeType.choices,
        default=ComputeType.ECS_FARGATE,
    )
    # Retired: per-infrastructure ceilings no longer exist (compute is serverless). Kept nullable-by-default
    # so rolling deploys keep working; drop both columns in a later release.
    max_cpu = models.FloatField(default=0, editable=False)
    max_memory = models.FloatField(default=0, editable=False)
    is_cloud_authenticated = models.BooleanField(default=False)
    is_mock = models.BooleanField(default=False, editable=False)
    code = models.TextField(null=True, blank=True)
    metadata = models.JSONField(null=True, blank=True)
    region = models.CharField(max_length=32, null=True, blank=True)
    provider_identity = models.JSONField(null=True, blank=True)
    provider_credential = models.TextField(null=True, blank=True, editable=False)
    # Consent-based trust (Azure): the single-use consent nonce hash and the tenant that granted
    # admin consent. Never serialized as-is (see CloudProviderAdapter.consent_status).
    provider_consent = models.JSONField(null=True, blank=True, editable=False)
    dns_label = models.CharField(max_length=16, unique=True, null=True, blank=True, editable=False)
    invited_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name='invited_infrastructures',
        blank=True,
    )
    onboarding_token_hash = models.CharField(max_length=128, null=True, blank=True, db_index=True)
    onboarding_token_used_at = models.DateTimeField(null=True, blank=True)
    onboarding_token_expires_at = models.DateTimeField(null=True, blank=True)
    policy_version = models.IntegerField(null=True, blank=True)
    onboarding_method = models.CharField(
        max_length=20,
        choices=OnboardingMethod.choices,
        default=OnboardingMethod.SCRIPT,
    )
    cfn_stack_name = models.CharField(max_length=128, null=True, blank=True)
    dns_teardown_requested_at = models.DateTimeField(null=True, blank=True)
    exited_at = models.DateTimeField(null=True, blank=True)
    # Trial mode (api/services/ttl.py): deleted automatically at expires_at unless extended.
    expires_at = models.DateTimeField(null=True, blank=True, db_index=True)
    ttl_warnings_sent = models.JSONField(default=list, blank=True)
    host_readiness_version = models.PositiveIntegerField(default=0)

    organization_id = models.UUIDField(editable=False)
    created_by_non_owner_under_orgs = models.BooleanField(default=False, editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [('user', 'name')]
        indexes = [
            models.Index(fields=['user', 'is_cloud_authenticated']),
        ]

    @staticmethod
    def hash_token(plaintext: str) -> str:
        return hashlib.sha256(plaintext.encode()).hexdigest()

    @staticmethod
    def parse_reported_policy_version(raw, cloud_provider="aws") -> int | None:
        from api.cloud_providers.registry import adapter_for

        adapter = adapter_for(cloud_provider)
        return adapter.parse_reported_policy_version(raw) if adapter else None

    def policy_refresh_required(self) -> bool:
        from api.cloud_providers.registry import adapter_for

        if self.policy_version is None:
            return True
        adapter = adapter_for(self.cloud_provider)
        required = adapter.required_policy_version(self.compute_type) if adapter else None
        return required is not None and self.policy_version < required

    def issue_onboarding_token(self) -> str:
        plaintext = secrets.token_urlsafe(32)
        self.onboarding_token_hash = self.hash_token(plaintext)
        self.onboarding_token_used_at = None
        self.onboarding_token_expires_at = timezone.now() + ONBOARDING_TOKEN_TTL
        self.save(update_fields=[
            "onboarding_token_hash", "onboarding_token_used_at", "onboarding_token_expires_at",
        ])
        return plaintext

    def mint_dns_label(self) -> str:
        if self.dns_label:
            return self.dns_label

        for _ in range(DNS_LABEL_MINT_MAX_ATTEMPTS):
            candidate = secrets.token_hex(8)
            try:
                with transaction.atomic():
                    ReservedDnsLabel.objects.create(label=candidate, infrastructure_id=self.id)
                    self.dns_label = candidate
                    self.save(update_fields=["dns_label"])
            except IntegrityError:
                self.dns_label = None
                continue
            return candidate

        raise DnsLabelMintExhausted(
            f"Could not mint a unique dns_label for infrastructure {self.id} after "
            f"{DNS_LABEL_MINT_MAX_ATTEMPTS} attempts."
        )

    def mark_dns_teardown_requested(self) -> None:
        if self.dns_teardown_requested_at is not None:
            return
        updated = type(self).objects.filter(
            id=self.id, dns_teardown_requested_at__isnull=True,
        ).update(dns_teardown_requested_at=timezone.now())
        if updated:
            self.refresh_from_db(fields=["dns_teardown_requested_at"])
