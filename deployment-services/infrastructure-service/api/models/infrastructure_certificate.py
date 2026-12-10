from django.db import models
from shared.utils.uuid import uuid7_pk


class InfrastructureCertificate(models.Model):
    TLS_PENDING = "PENDING"
    TLS_ISSUED = "ISSUED"
    TLS_FAILED = "FAILED"
    TLS_POLICY_STALE = "POLICY_STALE"
    TLS_STATUS_CHOICES = [
        (TLS_PENDING, "Pending"),
        (TLS_ISSUED, "Issued"),
        (TLS_FAILED, "Failed"),
        (TLS_POLICY_STALE, "Policy stale"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    infrastructure = models.OneToOneField(
        "Infrastructure",
        on_delete=models.CASCADE,
        related_name="certificate",
    )
    cert_arn = models.CharField(max_length=255, null=True, blank=True)
    validation_name = models.CharField(max_length=255, null=True, blank=True)
    validation_value = models.CharField(max_length=512, null=True, blank=True)
    tls_status = models.CharField(max_length=20, choices=TLS_STATUS_CHOICES, default=TLS_PENDING)
    tls_requested_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
