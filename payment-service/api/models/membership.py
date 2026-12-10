from django.db import models
from shared.enums.org_role import OrgRole

from api.common.utils.uuid import uuid7_pk


class MembershipQuerySet(models.QuerySet):
    def active(self):
        return self.filter(removed_at__isnull=True)


class Membership(models.Model):

    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    organization = models.ForeignKey(
        "api.Organization",
        on_delete=models.CASCADE,
        related_name="memberships",
    )
    account_id = models.UUIDField()
    role = models.CharField(max_length=20, choices=OrgRole.choices, default=OrgRole.VIEWER)
    version = models.IntegerField(default=1)
    removed_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = MembershipQuerySet.as_manager()

    class Meta:
        unique_together = [("organization", "account_id")]
