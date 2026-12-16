from django.db import models


class OrgTeardownPolicy(models.Model):
    """Per-organization defaults for cost safety nets. default_ttl_hours: new infrastructures in
    this organization expire after that many hours unless extended (None: off)."""

    organization_id = models.UUIDField(primary_key=True)
    default_ttl_hours = models.PositiveIntegerField(null=True, blank=True)
    updated_by = models.UUIDField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "org_teardown_policies"
