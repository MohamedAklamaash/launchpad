from django.conf import settings
from django.db import models
from shared.enums.cloud_provider import CloudProvider
from shared.enums.orchestrator import ComputeType
from shared.utils.uuid import uuid7_pk


class Infrastructure(models.Model):
    id = models.UUIDField(
        primary_key=True,
        default=uuid7_pk,
        editable=False,
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='infrastructures',
    )
    name = models.CharField(max_length=255)
    cloud_provider = models.CharField(
        max_length=30,
        choices = CloudProvider.choices
    )
    compute_type = models.CharField(
        max_length=30,
        choices=ComputeType.choices,
        default=ComputeType.ECS_FARGATE,
    )
    # Retired ceilings (no longer read or written); drop in a later release.
    max_cpu = models.FloatField(default=0, editable=False)
    max_memory = models.FloatField(default=0, editable=False)
    region = models.CharField(max_length=32, null=True, blank=True)
    provider_identity = models.JSONField(null=True, blank=True)
    is_cloud_authenticated = models.BooleanField(default=False)
    is_mock = models.BooleanField(default=False, editable=False)
    code = models.TextField(null=True, blank=True)
    metadata = models.JSONField(null=True, blank=True)
    invited_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        related_name='invited_infrastructures',
        blank=True,
    )

    dns_label = models.CharField(max_length=16, null=True, blank=True, editable=False)
    tls_status = models.CharField(max_length=20, null=True, blank=True, editable=False)
    dns_synced = models.BooleanField(default=False, editable=False)
    https_ready = models.BooleanField(default=False, editable=False)
    host_readiness_version = models.PositiveIntegerField(default=0, editable=False)

    exited_at = models.DateTimeField(null=True, blank=True, editable=False)

    organization_id = models.UUIDField(editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        unique_together = [('user', 'name')]
        indexes = [
            models.Index(fields=['user', 'is_cloud_authenticated']),
        ]
