from django.db import models
from shared.utils.uuid import uuid7_pk


class DiscoverySnapshot(models.Model):

    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    infrastructure = models.ForeignKey(
        'Infrastructure', on_delete=models.CASCADE, related_name='discovery_snapshots',
    )
    regions_key = models.CharField(max_length=512)
    payload = models.JSONField()
    fetched_at = models.DateTimeField()

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['infrastructure', 'regions_key'], name='unique_discovery_snapshot_regions',
            ),
        ]
