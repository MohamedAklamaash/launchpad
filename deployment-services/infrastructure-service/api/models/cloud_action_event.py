from django.db import models
from shared.utils.uuid import uuid7_pk


class CloudActionEvent(models.Model):
    """Who did what to which resource of a connected account, and how it went: one row per
    attempt at an inventory action, refusals and failures included."""

    OUTCOMES = ('done', 'already', 'refused', 'denied', 'failed')

    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    infrastructure = models.ForeignKey(
        'api.Infrastructure', on_delete=models.SET_NULL, null=True, blank=True, related_name='cloud_action_events',
    )
    infrastructure_id_text = models.CharField(max_length=64, blank=True, default='')
    actor_id = models.CharField(max_length=64, blank=True, default='')
    actor_role = models.CharField(max_length=16, blank=True, default='')
    action = models.CharField(max_length=32)
    kind = models.CharField(max_length=64)
    resource_id = models.TextField()
    resource_name = models.CharField(max_length=256, blank=True, default='')
    region = models.CharField(max_length=32, blank=True, default='')
    detail = models.JSONField(default=dict, blank=True)
    outcome = models.CharField(max_length=16)
    code = models.CharField(max_length=48, blank=True, default='')
    message = models.TextField(blank=True, default='')
    simulated = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=['infrastructure', 'created_at'], name='cae_infra_created_idx')]
