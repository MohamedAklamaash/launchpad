from django.db import models
from shared.utils.uuid import uuid7_pk


class ReservedDnsLabel(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    label = models.CharField(max_length=16, unique=True, db_index=True)
    infrastructure_id = models.UUIDField()
    reserved_at = models.DateTimeField(auto_now_add=True)
