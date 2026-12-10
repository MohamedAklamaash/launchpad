from django.db import models
from shared.utils.uuid import uuid7_pk

from api.models.application import Application


class Deployment(models.Model):
    TAG_SOURCE_RESOLVED_SHA = "resolved_sha"
    TAG_SOURCE_LATEST = "latest"
    TAG_SOURCE_CHOICES = [
        (TAG_SOURCE_RESOLVED_SHA, "Resolved SHA"),
        (TAG_SOURCE_LATEST, "Latest (unpinned)"),
    ]

    STATUS_SUCCEEDED = "SUCCEEDED"
    STATUS_FAILED = "FAILED"
    STATUS_CHOICES = [(STATUS_SUCCEEDED, "Succeeded"), (STATUS_FAILED, "Failed")]

    TRIGGERED_BY_DEPLOY = "DEPLOY"
    TRIGGERED_BY_ROLLBACK = "ROLLBACK"
    TRIGGERED_BY_CHOICES = [(TRIGGERED_BY_DEPLOY, "Deploy"), (TRIGGERED_BY_ROLLBACK, "Rollback")]

    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    application = models.ForeignKey(Application, on_delete=models.CASCADE, related_name="deployments")

    image_tag = models.CharField(max_length=255)
    image_digest = models.CharField(max_length=128, null=True, blank=True)
    commit_sha = models.CharField(max_length=255, null=True, blank=True)
    tag_source = models.CharField(max_length=20, choices=TAG_SOURCE_CHOICES)
    compute_type = models.CharField(max_length=30)

    env_keys = models.JSONField(default=list)
    env_values_hash = models.CharField(max_length=64)
    attached_database_ids = models.JSONField(default=list)
    cpu = models.FloatField()
    memory = models.FloatField()
    port = models.IntegerField()

    status = models.CharField(max_length=20, choices=STATUS_CHOICES)
    triggered_by = models.CharField(max_length=20, choices=TRIGGERED_BY_CHOICES)
    rolled_back_from = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="rollbacks",
    )

    build_id = models.CharField(max_length=255, null=True, blank=True)

    build_task_id = models.CharField(max_length=64, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "deployments"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["application", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.application_id}:{self.image_tag}"
