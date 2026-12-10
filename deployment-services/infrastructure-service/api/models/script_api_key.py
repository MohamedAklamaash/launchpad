import hashlib
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone
from shared.utils.uuid import uuid7_pk


class ScriptApiKey(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='script_api_keys',
    )
    key_hash = models.CharField(max_length=128, unique=True)
    account_id = models.UUIDField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    @staticmethod
    def hash_key(plaintext: str) -> str:
        return hashlib.sha256(plaintext.encode()).hexdigest()

    @classmethod
    def issue(cls, user, account_id=None) -> str:
        plaintext = f"lp_{secrets.token_urlsafe(32)}"
        cls.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=timezone.now())
        cls.objects.create(user=user, key_hash=cls.hash_key(plaintext), account_id=account_id)
        return plaintext

    @classmethod
    def authenticate(cls, plaintext):
        if not plaintext:
            return None
        try:
            return cls.objects.select_related('user').get(
                key_hash=cls.hash_key(plaintext), revoked_at__isnull=True,
            )
        except cls.DoesNotExist:
            return None
