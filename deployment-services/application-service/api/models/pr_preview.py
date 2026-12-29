from django.db import models
from shared.utils.uuid import uuid7_pk

from api.models.application import Application


class PullRequestPreview(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    application = models.OneToOneField(Application, on_delete=models.CASCADE, related_name="pr_preview")
    parent = models.ForeignKey(Application, on_delete=models.PROTECT, related_name="pr_previews")
    pr_number = models.PositiveIntegerField()
    pr_title = models.CharField(max_length=255, blank=True, default="")
    pr_url = models.CharField(max_length=512, blank=True, default="")
    head_sha = models.CharField(max_length=40)
    expires_at = models.DateTimeField()
    comment_id = models.BigIntegerField(null=True, blank=True)
    dropped_env_keys = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "pr_previews"
        constraints = [
            models.UniqueConstraint(fields=["parent", "pr_number"], name="pr_preview_one_per_pr"),
        ]
        indexes = [models.Index(fields=["expires_at"], name="pr_previews_expires_idx")]

    def __str__(self):
        return f"{self.parent_id}#{self.pr_number}"
