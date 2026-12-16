from django.db import models
from shared.utils.uuid import uuid7_pk


class DiscoverySnapshot(models.Model):
    """The last read-only inventory of a connected account for one set of regions. Served from
    here until its TTL passes or the user asks for a refresh; the cloud is never read per page."""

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
