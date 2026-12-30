from django.conf import settings
from django.db import models
from shared.utils.uuid import uuid7_pk


class SourceCredential(models.Model):
    """A token that lets Launchpad read a user's repositories on a non-GitHub provider: pasted by the user
    (`token_kind=pasted`) or issued by signing in with the provider (`oauth`, expiring, refreshed on use;
    `status=needs_reconnect` once the provider refuses the refresh token). `sealed_token` and
    `sealed_refresh_token` are AES-256-GCM under GITHUB_TOKEN_ENCRYPTION_KEYS and never leave the server."""

    PASTED = "pasted"
    OAUTH = "oauth"
    ACTIVE = "active"
    NEEDS_RECONNECT = "needs_reconnect"

    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="source_credentials")
    provider = models.CharField(max_length=16)
    base_url = models.CharField(max_length=255)
    account_label = models.CharField(max_length=255, blank=True, default="")
    sealed_token = models.TextField()
    token_kind = models.CharField(max_length=8, default="pasted")
    sealed_refresh_token = models.TextField(blank=True, default="")
    expires_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=16, default="active")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "source_credentials"
        constraints = [
            models.UniqueConstraint(fields=["user", "provider", "base_url"], name="source_credential_one_per_host"),
        ]

    def __str__(self):
        return f"{self.provider}@{self.base_url} for {self.user_id}"
