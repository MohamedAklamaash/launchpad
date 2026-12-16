import hashlib
import secrets

from django.db import models
from django.utils import timezone
from shared.utils.uuid import uuid7_pk


class BuildContext(models.Model):
    """One build's source context (a tarball), held for the in-cluster builder to fetch once over a
    single-use URL (api/views/build_context.py). The worker that fetched the GitHub source stores it;
    the API container serves it, so no shared disk is needed between them. Rows are short-lived:
    deleted when fetched or expired."""

    MAX_BYTES = 64 * 1024 * 1024
    TTL_SECONDS = 15 * 60

    id = models.UUIDField(primary_key=True, default=uuid7_pk, editable=False)
    application = models.ForeignKey("api.Application", on_delete=models.CASCADE, related_name="build_contexts")
    build_id = models.CharField(max_length=64, db_index=True)
    token_hash = models.CharField(max_length=128, unique=True)
    content = models.BinaryField()
    size_bytes = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    fetched_at = models.DateTimeField(null=True, blank=True)

    @staticmethod
    def hash_token(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    @classmethod
    def store(cls, application, build_id: str, content: bytes) -> tuple["BuildContext", str]:
        """Keeps the tarball and returns the row with the one-shot token, shown to nobody but the build pod."""
        if len(content) > cls.MAX_BYTES:
            raise ValueError(f"build context is {len(content)} bytes; the limit is {cls.MAX_BYTES}")
        token = secrets.token_urlsafe(32)
        row = cls.objects.create(
            application=application, build_id=build_id, token_hash=cls.hash_token(token), content=content,
            size_bytes=len(content), expires_at=timezone.now() + timezone.timedelta(seconds=cls.TTL_SECONDS),
        )
        return row, token

    @classmethod
    def take(cls, token: str):
        """The context for a live token, exactly once; expired rows are swept on the way."""
        now = timezone.now()
        cls.objects.filter(expires_at__lte=now).delete()
        if not token or len(token) > 128:
            return None
        row = cls.objects.filter(token_hash=cls.hash_token(token), fetched_at__isnull=True, expires_at__gt=now).first()
        if row is None:
            return None
        claimed = cls.objects.filter(id=row.id, fetched_at__isnull=True).update(fetched_at=now)
        return row if claimed else None
