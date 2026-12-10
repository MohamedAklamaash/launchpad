import json

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class EnvsDecryptionError(ValueError):
    pass


class EnvsNotMigratedError(EnvsDecryptionError):
    pass


class EnvsJSONQuotedTokenError(EnvsDecryptionError):
    pass


def multifernet() -> MultiFernet:
    return MultiFernet([Fernet(key) for key in settings.APP_ENVS_ENCRYPTION_KEYS])


def encrypt_value(value) -> str | None:
    if value is None:
        return None
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return multifernet().encrypt(payload).decode("ascii")


def looks_like_json_quoted_token(raw: str, fernet: MultiFernet) -> bool:
    if not (raw.startswith('"') and raw.endswith('"')):
        return False
    try:
        inner = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return False
    if not isinstance(inner, str):
        return False
    try:
        fernet.decrypt(inner.encode("ascii"))
    except InvalidToken:
        return False
    return True


def _is_plain_json(raw) -> bool:
    try:
        json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return False
    return True


def decrypt_value(raw) -> object:
    if raw is None:
        return None
    if not isinstance(raw, (str, bytes)):
        raise EnvsNotMigratedError(
            "envs column value is not text and not a string — cannot tell whether this "
            "is pre-migration data or something else"
        )
    fernet = multifernet()
    if isinstance(raw, str) and looks_like_json_quoted_token(raw, fernet):
        raise EnvsJSONQuotedTokenError(
            "envs column holds a Fernet token wrapped in JSON string quotes — repair "
            "with `manage.py repair_envs_encryption`"
        )
    try:
        payload = fernet.decrypt(raw.encode("ascii") if isinstance(raw, str) else raw)
    except InvalidToken as exc:
        if _is_plain_json(raw):
            raise EnvsNotMigratedError(
                "envs column holds plain JSON text, not ciphertext — either migration "
                "0037_encrypt_application_envs hasn't run against this database yet, or "
                "something wrote plaintext into an already-migrated column (see "
                "repair_envs_encryption)"
            ) from exc
        raise EnvsDecryptionError(
            "column value does not decrypt under any configured APP_ENVS_ENCRYPTION_KEYS"
        ) from exc
    return json.loads(payload)


class EncryptedJSONField(models.TextField):
    description = "Fernet-encrypted JSON"

    def get_prep_value(self, value):
        return encrypt_value(value)

    def from_db_value(self, value, expression, connection):
        return decrypt_value(value)

    def to_python(self, value):
        if value is None or isinstance(value, (dict, list)):
            return value
        try:
            return decrypt_value(value)
        except EnvsDecryptionError as exc:
            raise ValidationError(str(exc)) from exc

    def value_to_string(self, obj):
        return self.get_prep_value(self.value_from_object(obj))

    def formfield(self, **kwargs):
        return super().formfield(**{"form_class": forms.JSONField, **kwargs})
