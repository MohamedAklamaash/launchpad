from django.db import models


class Infrastructure(models.Model):
    id = models.UUIDField(primary_key=True, editable=False)
    user_id = models.UUIDField(null=True, blank=True)
    name = models.CharField(max_length=255, null=True, blank=True)
    status = models.CharField(max_length=50, default='active')
    organization_id = models.UUIDField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.name or self.id} (User: {self.user_id})"
