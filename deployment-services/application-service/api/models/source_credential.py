from django.conf import settings
from django.db import models
from shared.utils.uuid import uuid7_pk


class SourceCredential(models.Model):
    """A token the user pasted to let Launchpad read their repositories on a non-GitHub provider.
    `sealed_token` is AES-256-GCM under GITHUB_TOKEN_ENCRYPTION_KEYS and never leaves the server."""

    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="source_credentials")
    provider = models.CharField(max_length=16)
    base_url = models.CharField(max_length=255)
    account_label = models.CharField(max_length=255, blank=True, default="")
    sealed_token = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "source_credentials"
        constraints = [
            models.UniqueConstraint(fields=["user", "provider", "base_url"], name="source_credential_one_per_host"),
        ]

    def __str__(self):
        return f"{self.provider}@{self.base_url} for {self.user_id}"
