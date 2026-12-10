from django.db import models
from shared.utils.uuid import uuid7_pk


class CustomDomainRoute(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    infrastructure_id = models.UUIDField()
    application_id = models.UUIDField()
    hostname = models.CharField(max_length=255, unique=True)
    cert_arn = models.CharField(max_length=512)
    host_forward_rule_arn = models.CharField(max_length=512)
    host_redirect_rule_arn = models.CharField(max_length=512, null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'custom_domain_routes'
        indexes = [
            models.Index(fields=['application_id']),
            models.Index(fields=['infrastructure_id']),
        ]
