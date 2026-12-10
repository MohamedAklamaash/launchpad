from django.db import models


class Organization(models.Model):

    id = models.UUIDField(primary_key=True, editable=False)
    owner_account_id = models.UUIDField()
    version = models.IntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
