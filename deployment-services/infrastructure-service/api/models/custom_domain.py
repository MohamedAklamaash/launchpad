import hmac
import secrets
from datetime import timedelta

import idna
from django.conf import settings
from django.db import IntegrityError, models, transaction
from django.utils import timezone
from shared.utils.uuid import uuid7_pk
from shared.validators.hostname import InvalidHostnameError, validate_hostname_syntax

__all__ = [
    "MAX_CONSECUTIVE_VERIFICATION_FAILURES",
    "PENDING_CLAIM_TTL",
    "CustomDomain",
    "HostnameAlreadyValidatedError",
    "IllegalStatusTransitionError",
    "InvalidHostnameError",
    "ReservedSuffixError",
    "normalize_hostname",
    "reject_reserved_suffix",
    "validate_hostname_syntax",
]

PENDING_CLAIM_TTL = timedelta(hours=72)

MAX_CONSECUTIVE_VERIFICATION_FAILURES = 3


class ReservedSuffixError(ValueError):
    pass


class HostnameAlreadyValidatedError(ValueError):
    pass


class IllegalStatusTransitionError(ValueError):
    pass


def normalize_hostname(raw: str) -> str:
    labels = raw.strip().rstrip(".").split(".")
    normalized_labels = []
    for label in labels:
        if not label:
            raise InvalidHostnameError(f"{raw!r} contains an empty label.")
        try:
            ascii_label = idna.encode(label, uts46=True).decode("ascii")
        except idna.IDNAError as exc:
            raise InvalidHostnameError(f"{raw!r} contains an invalid label {label!r}: {exc}") from exc
        normalized_labels.append(ascii_label.lower())
    return ".".join(normalized_labels)


def reject_reserved_suffix(normalized_hostname: str) -> None:
    reserved = getattr(settings, "RESERVED_DOMAIN_SUFFIX", None)
    suffix = normalize_hostname(reserved) if reserved else None
    if suffix and (normalized_hostname == suffix or normalized_hostname.endswith(f".{suffix}")):
        raise ReservedSuffixError(f"{normalized_hostname!r} falls under the reserved platform domain.")

    root = getattr(settings, "PLATFORM_ROOT_DOMAIN", None)
    if root:
        normalized_root = normalize_hostname(root)
        if normalized_hostname == normalized_root or normalized_hostname.endswith(f".{normalized_root}"):
            raise ReservedSuffixError(f"{normalized_hostname!r} falls under the platform's root domain.")


class CustomDomain(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    infrastructure = models.ForeignKey(
        'Infrastructure',
        on_delete=models.CASCADE,
        related_name='custom_domains',
    )
    application_id = models.UUIDField(null=True, blank=True)
    hostname = models.CharField(max_length=255)
    status = models.CharField(max_length=20, choices=[
        ('PENDING', 'Pending'),
        ('VALIDATED', 'Validated'),
        ('DISABLING', 'Disabling'),
        ('DISABLED', 'Disabled'),
    ], default='PENDING')
    cert_arn = models.CharField(max_length=512, null=True, blank=True)
    aws_account_id = models.CharField(max_length=32, null=True, blank=True)
    ownership_token_hash = models.CharField(max_length=64, null=True, blank=True)
    expires_at = models.DateTimeField()
    last_verified_at = models.DateTimeField(null=True, blank=True)
    verification_failure_count = models.PositiveIntegerField(default=0)
    # alb (legacy: certificate on the load balancer) or cdn (own distribution, us-east-1 cert).
    routing_mode = models.CharField(max_length=8, default='alb')
    # Where the hostname must point once verified (the domain's CloudFront distribution).
    routing_target = models.CharField(max_length=255, null=True, blank=True)
    # The customer's own hosted zone Launchpad writes into, and exactly what it wrote there,
    # so every teardown path (delete, expiry, a lost validation race) removes it again.
    dns_zone_id = models.CharField(max_length=64, null=True, blank=True)
    dns_records = models.JSONField(default=list, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['hostname', 'status']),
            models.Index(fields=['infrastructure', 'application_id']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['hostname'],
                condition=models.Q(status='VALIDATED'),
                name='unique_validated_custom_domain_hostname',
            ),
        ]

    @property
    def is_expired(self) -> bool:
        return self.status == 'PENDING' and self.expires_at < timezone.now()

    @staticmethod
    def hash_ownership_token(plaintext: str) -> str:
        import hashlib
        return hashlib.sha256(plaintext.encode()).hexdigest()

    def issue_ownership_token(self) -> str:
        plaintext = secrets.token_urlsafe(32)
        self.ownership_token_hash = self.hash_ownership_token(plaintext)
        return plaintext

    def check_ownership_token(self, candidate: str) -> bool:
        if not self.ownership_token_hash or not candidate:
            return False
        return hmac.compare_digest(self.ownership_token_hash, self.hash_ownership_token(candidate))

    @classmethod
    def reserve(cls, hostname: str, infrastructure, application_id) -> tuple["CustomDomain", str]:
        normalized = normalize_hostname(hostname)
        validate_hostname_syntax(normalized)
        reject_reserved_suffix(normalized)
        domain = cls(
            hostname=normalized,
            infrastructure=infrastructure,
            application_id=application_id,
            expires_at=timezone.now() + PENDING_CLAIM_TTL,
        )
        plaintext = domain.issue_ownership_token()
        domain.save()
        return domain, plaintext

    def mark_validated(self) -> None:
        try:
            with transaction.atomic():
                locked = CustomDomain.objects.select_for_update().get(pk=self.pk)
                if locked.status != 'PENDING':
                    raise IllegalStatusTransitionError(
                        f"Cannot validate a CustomDomain in status {locked.status!r}."
                    )
                if locked.is_expired:
                    raise IllegalStatusTransitionError(
                        f"PENDING claim on {locked.hostname!r} expired at {locked.expires_at}."
                    )
                locked.status = 'VALIDATED'
                locked.last_verified_at = timezone.now()
                locked.verification_failure_count = 0
                locked.save(update_fields=['status', 'last_verified_at', 'verification_failure_count'])
        except IntegrityError as exc:
            raise HostnameAlreadyValidatedError(
                f"{self.hostname!r} is already validated on another infrastructure."
            ) from exc
        self.status = locked.status
        self.last_verified_at = locked.last_verified_at
        self.verification_failure_count = locked.verification_failure_count

    def mark_disabling(self) -> None:
        with transaction.atomic():
            locked = CustomDomain.objects.select_for_update().get(pk=self.pk)
            if locked.status in ('DISABLING', 'DISABLED'):
                self.status = locked.status
                return
            if locked.status not in ('PENDING', 'VALIDATED'):
                raise IllegalStatusTransitionError(
                    f"Cannot disable a CustomDomain in status {locked.status!r}."
                )
            locked.status = 'DISABLING'
            locked.save(update_fields=['status'])
        self.status = locked.status

    def mark_disabled(self) -> None:
        with transaction.atomic():
            locked = CustomDomain.objects.select_for_update().get(pk=self.pk)
            if locked.status == 'DISABLED':
                self.status = locked.status
                self.cert_arn = locked.cert_arn
                return
            if locked.status != 'DISABLING':
                raise IllegalStatusTransitionError(
                    f"Cannot mark DISABLED from status {locked.status!r}; must be DISABLING."
                )
            locked.status = 'DISABLED'
            locked.cert_arn = None
            locked.save(update_fields=['status', 'cert_arn'])
        self.status = locked.status
        self.cert_arn = locked.cert_arn

    def record_verification_failure(self) -> bool:
        with transaction.atomic():
            locked = CustomDomain.objects.select_for_update().get(pk=self.pk)
            if locked.status != 'VALIDATED':
                self.status = locked.status
                return False
            locked.verification_failure_count += 1
            locked.save(update_fields=['verification_failure_count'])
        self.verification_failure_count = locked.verification_failure_count
        return locked.verification_failure_count >= MAX_CONSECUTIVE_VERIFICATION_FAILURES

    def record_verification_success(self) -> None:
        now = timezone.now()
        CustomDomain.objects.filter(pk=self.pk).update(
            verification_failure_count=0, last_verified_at=now,
        )
        self.verification_failure_count = 0
        self.last_verified_at = now
