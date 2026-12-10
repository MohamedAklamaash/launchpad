import hashlib

from django.db import models
from shared.utils.uuid import uuid7_pk


class Database(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    environment = models.ForeignKey(
        'Environment',
        on_delete=models.CASCADE,
        related_name='databases',
    )

    name = models.CharField(max_length=32)
    engine = models.CharField(max_length=16, choices=[
        ('postgres', 'PostgreSQL'),
        ('mysql', 'MySQL'),
        ('redis', 'Redis'),
        ('docdb', 'DocumentDB'),
    ])
    engine_version = models.CharField(max_length=16)
    instance_class = models.CharField(max_length=32)
    allocated_storage = models.IntegerField(null=True, blank=True)

    status = models.CharField(max_length=20, choices=[
        ('PENDING', 'Pending'),
        ('PROVISIONING', 'Provisioning'),
        ('ACTIVE', 'Active'),
        ('ERROR', 'Error'),
        ('DELETING', 'Deleting'),
        ('DELETED', 'Deleted'),
    ], default='PENDING')
    host = models.CharField(max_length=255, null=True, blank=True)
    port = models.IntegerField(null=True, blank=True)
    secret_arn = models.CharField(max_length=512, null=True, blank=True)

    final_snapshot_id = models.CharField(max_length=255, null=True, blank=True)

    error_message = models.TextField(null=True, blank=True)

    organization_id = models.UUIDField(editable=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'databases'
        indexes = [
            models.Index(fields=['environment', 'status']),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['environment', 'name'],
                condition=~models.Q(status='DELETED'),
                name='unique_live_database_name_per_environment',
            ),
        ]

    def module_name(self) -> str:
        return f"db_{hashlib.md5(str(self.id).encode()).hexdigest()[:8]}"

    def snapshot_identifier(self) -> str:
        return f"lp-final-{self.id}"

    def save(self, *args, **kwargs):
        if not self.final_snapshot_id:
            self.final_snapshot_id = self.snapshot_identifier()
        super().save(*args, **kwargs)
