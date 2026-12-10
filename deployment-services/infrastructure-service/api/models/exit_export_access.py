from django.db import models
from shared.utils.uuid import uuid7_pk


class ExitExportAccess(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    request_id = models.CharField(max_length=36)
    user_id = models.UUIDField()
    infrastructure_id = models.UUIDField(null=True, blank=True)
    action = models.CharField(max_length=20, default="export")
    status_code = models.IntegerField()
    app_count = models.IntegerField(default=0)
    bytes = models.IntegerField(default=0)
    duration_ms = models.IntegerField(default=0)
    client_ip = models.CharField(max_length=64, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "exit_export_access"
        indexes = [
            models.Index(fields=["infrastructure_id", "created_at"], name="exit_export_infra_idx"),
            models.Index(fields=["user_id", "created_at"], name="exit_export_user_idx"),
        ]
