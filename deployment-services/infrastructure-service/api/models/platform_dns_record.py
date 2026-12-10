from django.db import models
from shared.utils.uuid import uuid7_pk


class PlatformDnsRecord(models.Model):
    KIND_EDGE = "edge"
    KIND_WILDCARD = "wildcard"
    KIND_VALIDATION = "validation"
    KIND_CHOICES = [
        (KIND_EDGE, "Edge indirection"),
        (KIND_WILDCARD, "Wildcard to edge"),
        (KIND_VALIDATION, "ACM validation"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    infrastructure_id = models.UUIDField(db_index=True)
    kind = models.CharField(max_length=20, choices=KIND_CHOICES)
    record_name = models.CharField(max_length=255)
    record_type = models.CharField(max_length=10, default="CNAME")
    record_value = models.CharField(max_length=512)
    ttl = models.IntegerField()
    synced_at = models.DateTimeField(null=True, blank=True)
    change_id = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["infrastructure_id", "record_name", "record_type"],
                name="unique_platform_dns_record_per_infra",
            ),
        ]
        indexes = [
            models.Index(fields=["infrastructure_id"]),
        ]
