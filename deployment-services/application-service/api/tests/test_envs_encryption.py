import importlib
import json
import logging
import uuid

import pytest
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import override_settings

from api.common.envs_encryption import DEV_FALLBACK_KEY, load_keys
from api.fields import (
    EncryptedJSONField,
    EnvsDecryptionError,
    EnvsJSONQuotedTokenError,
    EnvsNotMigratedError,
    decrypt_value,
)
from api.services.deployment_snapshot import snapshot_env

SECRET_VALUE = "sk-live-H1-SEEDED-SECRET-" + uuid.uuid4().hex
KEY_OLD = Fernet.generate_key().decode()
KEY_NEW = Fernet.generate_key().decode()


@pytest.fixture
def app(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
    infra = Infrastructure.objects.create(
        user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
    )
    return Application.objects.create(
        user=user, infrastructure=infra, name="my-app",
        project_remote_url="https://github.com/o/r", project_branch="main",
        project_commit_hash="a" * 40, envs={"NODE_ENV": "production", "API_KEY": SECRET_VALUE},
        port=8080, alloted_cpu=256, alloted_memory=512, attached_database_ids=[],
    )


def _raw_envs_column(app_id) -> str:
    from api.models.application import Application

    prepped = Application._meta.get_field("id").get_db_prep_value(app_id, connection)
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT envs FROM {_table()} WHERE id = %s", [prepped])
        return cursor.fetchone()[0]


def _table() -> str:
    from api.models.application import Application
    return Application._meta.db_table


def _prepped_id(app_id):
    from api.models.application import Application
    return Application._meta.get_field("id").get_db_prep_value(app_id, connection)


@pytest.mark.django_db
def test_round_trip_through_the_orm(app):
    app.refresh_from_db()
    assert app.envs == {"NODE_ENV": "production", "API_KEY": SECRET_VALUE}


@pytest.mark.django_db
def test_ciphertext_on_disk_never_the_plaintext_value(app):
    raw = _raw_envs_column(app.id)
    assert SECRET_VALUE not in raw
    assert "API_KEY" not in raw
    assert decrypt_value(raw) == {"NODE_ENV": "production", "API_KEY": SECRET_VALUE}


@pytest.mark.django_db
def test_empty_and_null_envs_round_trip(schema_db):
    from api.models.application import Application
    from api.models.infrastructure import Infrastructure
    from api.models.user import User

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
    infra = Infrastructure.objects.create(
        user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
    )
    empty = Application.objects.create(
        user=user, infrastructure=infra, name="empty-app", project_remote_url="https://github.com/o/r",
        project_branch="main", project_commit_hash="a" * 40, envs={}, port=8080,
        alloted_cpu=256, alloted_memory=512, attached_database_ids=[],
    )
    null = Application.objects.create(
        user=user, infrastructure=infra, name="null-app", project_remote_url="https://github.com/o/r",
        project_branch="main", project_commit_hash="a" * 40, envs=None, port=8080,
        alloted_cpu=256, alloted_memory=512, attached_database_ids=[],
    )
    empty.refresh_from_db()
    null.refresh_from_db()
    assert empty.envs == {}
    assert null.envs is None
    assert _raw_envs_column(null.id) is None


@pytest.mark.django_db
def test_rotation_old_key_decrypts_rotate_reencrypts_then_old_key_removed(app):
    from io import StringIO

    from django.core.management import call_command

    with override_settings(APP_ENVS_ENCRYPTION_KEYS=(KEY_OLD,)):
        app.envs = {"API_KEY": SECRET_VALUE}
        app.save(update_fields=["envs"])

    raw_before = _raw_envs_column(app.id)
    assert Fernet(KEY_OLD).decrypt(raw_before.encode("ascii"))
    with pytest.raises(InvalidToken):
        Fernet(KEY_NEW).decrypt(raw_before.encode("ascii"))

    with override_settings(APP_ENVS_ENCRYPTION_KEYS=(KEY_NEW, KEY_OLD)):
        out = StringIO()
        call_command("rotate_envs_encryption_key", stdout=out)
        assert "rotated=1" in out.getvalue()

        raw_after = _raw_envs_column(app.id)
        assert Fernet(KEY_NEW).decrypt(raw_after.encode("ascii"))

        out2 = StringIO()
        call_command("rotate_envs_encryption_key", stdout=out2)
        assert "rotated=0" in out2.getvalue()
        assert "already_current=1" in out2.getvalue()

    with override_settings(APP_ENVS_ENCRYPTION_KEYS=(KEY_NEW,)):
        app.refresh_from_db()
        assert app.envs == {"API_KEY": SECRET_VALUE}


@pytest.mark.django_db
def test_rotate_dry_run_reports_but_does_not_write(app):
    from io import StringIO

    from django.core.management import call_command

    with override_settings(APP_ENVS_ENCRYPTION_KEYS=(KEY_OLD,)):
        app.envs = {"API_KEY": SECRET_VALUE}
        app.save(update_fields=["envs"])
    raw_before = _raw_envs_column(app.id)

    with override_settings(APP_ENVS_ENCRYPTION_KEYS=(KEY_NEW, KEY_OLD)):
        out = StringIO()
        call_command("rotate_envs_encryption_key", "--dry-run", stdout=out)
        assert "[dry-run]" in out.getvalue()
        assert "rotated=1" in out.getvalue()

    assert _raw_envs_column(app.id) == raw_before


@pytest.mark.django_db
def test_migration_encrypts_existing_plaintext_rows(app):
    import importlib
    import json

    from django.apps import apps as django_apps

    migration = importlib.import_module("api.migrations.0037_encrypt_application_envs")
    encrypt_existing_envs = migration.encrypt_existing_envs
    decrypt_existing_envs = migration.decrypt_existing_envs

    plaintext = json.dumps({"API_KEY": SECRET_VALUE, "NODE_ENV": "staging"})
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", [plaintext, _prepped_id(app.id)])
    assert SECRET_VALUE in _raw_envs_column(app.id)

    schema_editor = type("SchemaEditor", (), {"connection": connection})()
    encrypt_existing_envs(django_apps, schema_editor)

    raw = _raw_envs_column(app.id)
    assert SECRET_VALUE not in raw
    app.refresh_from_db()
    assert app.envs == {"API_KEY": SECRET_VALUE, "NODE_ENV": "staging"}

    decrypt_existing_envs(django_apps, schema_editor)
    raw_reversed = _raw_envs_column(app.id)
    assert json.loads(raw_reversed) == {"API_KEY": SECRET_VALUE, "NODE_ENV": "staging"}


@pytest.mark.django_db
def test_post_migration_plaintext_in_column_is_an_error(app):
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", ['{"A": "b"}', _prepped_id(app.id)])

    with pytest.raises(EnvsNotMigratedError):
        app.refresh_from_db()


def test_load_keys_requires_a_key_outside_dev_mode():
    with pytest.raises(ValueError, match="APP_ENVS_ENCRYPTION_KEYS must be set"):
        load_keys("", is_dev=False)


def test_load_keys_falls_back_to_the_fixed_dev_key(caplog):
    with caplog.at_level(logging.WARNING):
        keys = load_keys("", is_dev=True)
    assert keys == (DEV_FALLBACK_KEY,)
    assert "NOT confidential" in caplog.text


def test_load_keys_rejects_a_malformed_key():
    with pytest.raises(ValueError, match="invalid Fernet key"):
        load_keys("not-a-real-fernet-key", is_dev=False)


def test_load_keys_parses_comma_separated_newest_first():
    keys = load_keys(f"{KEY_NEW}, {KEY_OLD}", is_dev=False)
    assert keys == (KEY_NEW, KEY_OLD)


@pytest.mark.django_db
def test_snapshot_hash_is_unchanged_by_the_encrypt_decrypt_round_trip(app):
    plain = {"NODE_ENV": "production", "API_KEY": SECRET_VALUE}
    _, hash_from_the_dict_directly = snapshot_env(app.id, plain)

    app.refresh_from_db()
    _, hash_after_round_trip = snapshot_env(app.id, app.envs)

    assert hash_from_the_dict_directly == hash_after_round_trip
    assert SECRET_VALUE not in hash_after_round_trip


@pytest.mark.django_db
def test_admin_form_round_trips_a_dict_not_a_string(app):
    from django import forms
    from django.forms import modelform_factory

    from api.models.application import Application

    Form = modelform_factory(Application, fields=["envs"])
    field = Form.base_fields["envs"]
    assert isinstance(field, forms.JSONField)

    form = Form(data={"envs": '{"NODE_ENV": "staging"}'}, instance=app)
    assert form.is_valid(), form.errors
    assert form.cleaned_data["envs"] == {"NODE_ENV": "staging"}

    saved = form.save()
    assert isinstance(saved.envs, dict)
    saved.refresh_from_db()
    assert saved.envs == {"NODE_ENV": "staging"}


@pytest.mark.django_db
def test_no_plaintext_env_value_in_logs_during_task_definition_creation(caplog):
    from unittest.mock import MagicMock, patch

    from aws.ecs import ECSClient as RealECSClient

    from api.mock.mock_session import MockSession
    from api.models.application import Application
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.user import User
    from api.services.application_deployment_service import ApplicationDeploymentService

    user = User.objects.create(id=uuid.uuid4(), email=f"u-{uuid.uuid4()}@x.com", user_name="t")
    infra = Infrastructure.objects.create(
        user=user, name=f"infra-{uuid.uuid4()}", cloud_provider="aws",
    )
    env = Environment.objects.create(
        infrastructure=infra,
        ecr_repository_url="123456789012.dkr.ecr.us-east-1.amazonaws.com/launchpad-abc",
        ecs_task_execution_role_arn="arn:aws:iam::123456789012:role/exec",
    )
    application = Application.objects.create(
        user=user, infrastructure=infra, name="my-app", project_remote_url="https://github.com/o/r",
        project_branch="main", project_commit_hash="", envs={"API_KEY": SECRET_VALUE}, port=8080,
        alloted_cpu=256, alloted_memory=512, attached_database_ids=[],
    )
    session = MockSession(region="us-east-1", account_id="123456789012", infra_id=str(infra.id))
    service = ApplicationDeploymentService()

    real_client = RealECSClient.__new__(RealECSClient)
    real_client.client = MagicMock()
    real_client.client.register_task_definition.return_value = {"taskDefinition": {"taskDefinitionArn": "arn:x"}}

    with caplog.at_level(logging.DEBUG), \
            patch("api.services.application_deployment_service.ECSClient", return_value=real_client):
        service._create_task_definition(session, application, env, resolved_sha="a" * 40)

    assert "API_KEY" in caplog.text
    assert SECRET_VALUE not in caplog.text


def _rotate_command():
    module = importlib.import_module("api.management.commands.rotate_envs_encryption_key")
    return module.Command()


@pytest.mark.django_db
def test_json_quoted_fernet_token_raises_a_distinct_error(app):
    raw = _raw_envs_column(app.id)
    json_quoted = json.dumps(raw)
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", [json_quoted, _prepped_id(app.id)])

    with pytest.raises(EnvsJSONQuotedTokenError):
        app.refresh_from_db()


@pytest.mark.django_db
def test_a_json_quoted_token_would_decrypt_if_we_let_it(app):
    from api.fields import multifernet

    raw = _raw_envs_column(app.id)
    json_quoted = json.dumps(raw).encode("ascii")
    assert multifernet().decrypt(json_quoted) == multifernet().decrypt(raw.encode("ascii"))


def test_not_migrated_error_for_plain_json_text():
    with pytest.raises(EnvsNotMigratedError):
        decrypt_value('{"NODE_ENV": "production"}')


def test_not_migrated_error_for_a_non_string_value():
    with pytest.raises(EnvsNotMigratedError):
        decrypt_value({"NODE_ENV": "production"})


@pytest.mark.django_db
def test_repair_command_unwraps_a_json_quoted_token(app):
    from io import StringIO

    from django.core.management import call_command

    raw = _raw_envs_column(app.id)
    json_quoted = json.dumps(raw)
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", [json_quoted, _prepped_id(app.id)])

    out = StringIO()
    call_command("repair_envs_encryption", stdout=out)
    assert "json_quoted_repaired=1" in out.getvalue()

    app.refresh_from_db()
    assert app.envs == {"NODE_ENV": "production", "API_KEY": SECRET_VALUE}
    repaired_raw = _raw_envs_column(app.id)
    assert repaired_raw != raw
    assert not repaired_raw.startswith('"')


@pytest.mark.django_db
def test_repair_command_encrypts_plaintext_json_left_by_old_code(app):
    from io import StringIO

    from django.core.management import call_command

    plaintext = json.dumps({"API_KEY": SECRET_VALUE, "NODE_ENV": "staging"})
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", [plaintext, _prepped_id(app.id)])

    out = StringIO()
    call_command("repair_envs_encryption", stdout=out)
    assert "plaintext_repaired=1" in out.getvalue()

    raw = _raw_envs_column(app.id)
    assert SECRET_VALUE not in raw
    app.refresh_from_db()
    assert app.envs == {"API_KEY": SECRET_VALUE, "NODE_ENV": "staging"}


@pytest.mark.django_db
def test_repair_command_leaves_healthy_rows_untouched(app):
    from io import StringIO

    from django.core.management import call_command

    raw_before = _raw_envs_column(app.id)
    out = StringIO()
    call_command("repair_envs_encryption", stdout=out)
    assert "ok=1" in out.getvalue()
    assert _raw_envs_column(app.id) == raw_before


@pytest.mark.django_db
def test_repair_command_reports_unrepairable_without_writing(app):
    from io import StringIO

    from django.core.management import call_command

    garbage = "not json and not a fernet token {{{"
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", [garbage, _prepped_id(app.id)])

    out, err = StringIO(), StringIO()
    call_command("repair_envs_encryption", stdout=out, stderr=err)
    assert "unrepairable=1" in out.getvalue()
    assert str(_prepped_id(app.id)) in err.getvalue()
    assert _raw_envs_column(app.id) == garbage


@pytest.mark.django_db
def test_repair_command_dry_run_does_not_write(app):
    from io import StringIO

    from django.core.management import call_command

    plaintext = json.dumps({"A": "b"})
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", [plaintext, _prepped_id(app.id)])

    out = StringIO()
    call_command("repair_envs_encryption", "--dry-run", stdout=out)
    assert "[dry-run]" in out.getvalue()
    assert "plaintext_repaired=1" in out.getvalue()
    assert _raw_envs_column(app.id) == plaintext


@pytest.mark.django_db
def test_rotate_reports_changed_concurrently_and_does_not_clobber_it(app):
    with override_settings(APP_ENVS_ENCRYPTION_KEYS=(KEY_OLD,)):
        app.envs = {"API_KEY": SECRET_VALUE}
        app.save(update_fields=["envs"])
        stale_raw = _raw_envs_column(app.id)

        app.envs = {"API_KEY": "rotated-out-from-under-us"}
        app.save(update_fields=["envs"])
        concurrent_raw = _raw_envs_column(app.id)
        assert concurrent_raw != stale_raw

        multi = MultiFernet([Fernet(KEY_NEW), Fernet(KEY_OLD)])
        command = _rotate_command()
        outcome = command._rotate_one(_table(), _prepped_id(app.id), stale_raw, multi, dry_run=False)

        assert outcome == "changed_concurrently"
        assert _raw_envs_column(app.id) == concurrent_raw
        app.refresh_from_db()
        assert app.envs == {"API_KEY": "rotated-out-from-under-us"}


@pytest.mark.django_db
def test_rotate_uses_multifernet_rotate_not_decrypt_reencrypt_json(app):
    with override_settings(APP_ENVS_ENCRYPTION_KEYS=(KEY_OLD,)):
        app.envs = {"API_KEY": SECRET_VALUE}
        app.save(update_fields=["envs"])
    raw = _raw_envs_column(app.id)

    multi = MultiFernet([Fernet(KEY_NEW), Fernet(KEY_OLD)])
    expected = multi.rotate(raw.encode("ascii")).decode("ascii")

    command = _rotate_command()
    outcome = command._rotate_one(_table(), _prepped_id(app.id), raw, multi, dry_run=False)
    assert outcome == "rotated"
    stored = _raw_envs_column(app.id)
    assert Fernet(KEY_NEW).decrypt(stored.encode("ascii")) == Fernet(KEY_NEW).decrypt(expected.encode("ascii"))


def test_load_keys_refuses_dev_fallback_key_outside_dev():
    with pytest.raises(ValueError, match="must not include"):
        load_keys(DEV_FALLBACK_KEY, is_dev=False)


def test_load_keys_allows_the_dev_fallback_key_under_dev_mode():
    assert load_keys(DEV_FALLBACK_KEY, is_dev=True) == (DEV_FALLBACK_KEY,)


def test_dev_fallback_key_is_derived_deterministically():
    from api.common.envs_encryption import _derive_dev_fallback_key

    assert _derive_dev_fallback_key() == DEV_FALLBACK_KEY
    Fernet(DEV_FALLBACK_KEY)


def test_settings_key_is_generated_not_a_committed_literal():
    import test_settings

    key = test_settings.APP_ENVS_ENCRYPTION_KEYS[0]
    Fernet(key)
    assert key != DEV_FALLBACK_KEY


@pytest.mark.django_db
def test_delete_application_succeeds_when_envs_is_corrupted(app, monkeypatch):
    from unittest.mock import MagicMock

    from api.services.application_service import ApplicationService

    monkeypatch.setattr("api.services.application_service.DeploymentLock", MagicMock())

    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", ["garbage", _prepped_id(app.id)])

    service = ApplicationService()
    service.delete_application(str(app.user_id), str(app.id))

    from api.models.application import Application
    assert not Application.objects.filter(id=app.id).exists()


@pytest.mark.django_db
def test_list_applications_succeeds_when_one_apps_envs_is_corrupted(app):
    from api.models.application import Application
    from api.services.application_service import ApplicationService

    other = Application.objects.create(
        user_id=app.user_id, infrastructure_id=app.infrastructure_id, name="other-app",
        project_remote_url="https://github.com/o/r", project_branch="main",
        project_commit_hash="b" * 40, envs={"OK": "1"}, port=8080,
        alloted_cpu=256, alloted_memory=512, attached_database_ids=[],
    )
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", ["garbage", _prepped_id(app.id)])

    service = ApplicationService()
    apps = list(service.get_user_applications(str(app.user_id), str(app.infrastructure_id)))

    names = {a.name for a in apps}
    assert names == {"my-app", "other-app"}
    ids = {a.id for a in apps}
    assert other.id in ids


@pytest.mark.django_db
def test_get_by_id_defer_envs_does_not_decrypt_until_accessed(app):
    from api.repositories.application import ApplicationRepository

    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", ["garbage", _prepped_id(app.id)])

    fetched = ApplicationRepository().get_by_id(str(app.id), defer_envs=True)
    assert fetched.name == "my-app"

    with pytest.raises(EnvsDecryptionError):
        fetched.envs  # noqa: B018 — accessing a deferred field triggers its lazy load


def test_envs_decryption_canary_skips_an_empty_table(schema_db):
    from api.apps import _envs_decryption_canary

    _envs_decryption_canary()


@pytest.mark.django_db
def test_envs_decryption_canary_skips_pre_migration_rows(app, monkeypatch):
    def _raise_not_migrated(raw):
        raise EnvsNotMigratedError("not migrated")

    monkeypatch.setattr("api.fields.decrypt_value", _raise_not_migrated)

    from api.apps import _envs_decryption_canary

    _envs_decryption_canary()


@pytest.mark.django_db
def test_envs_decryption_canary_skips_a_real_pre_migration_row(app):
    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", ['{"NODE_ENV": "production"}', _prepped_id(app.id)])

    from api.apps import _envs_decryption_canary

    _envs_decryption_canary()


@pytest.mark.django_db
def test_envs_decryption_canary_passes_with_a_healthy_row(app):
    from api.apps import _envs_decryption_canary

    _envs_decryption_canary()


@pytest.mark.django_db
def test_envs_decryption_canary_raises_and_logs_on_a_wrong_key(app, caplog):
    from api.apps import _envs_decryption_canary

    with override_settings(APP_ENVS_ENCRYPTION_KEYS=(KEY_NEW,)), \
            caplog.at_level(logging.CRITICAL), \
            pytest.raises(EnvsDecryptionError):
        _envs_decryption_canary()
    assert "refusing to start" in caplog.text


@pytest.mark.django_db
def test_update_view_returns_generic_500_when_envs_is_corrupted(app, caplog):
    from types import SimpleNamespace

    from rest_framework.test import APIRequestFactory, force_authenticate

    from api.views.application import ApplicationUpdateView

    with connection.cursor() as cursor:
        cursor.execute(f"UPDATE {_table()} SET envs = %s WHERE id = %s", ["garbage", _prepped_id(app.id)])

    view = ApplicationUpdateView.as_view()
    req = APIRequestFactory().patch(f"/api/v1/applications/{app.id}/", {"description": "new"}, format="json")
    force_authenticate(req, user=SimpleNamespace(id=str(app.user_id), is_authenticated=True))

    with caplog.at_level(logging.ERROR):
        resp = view(req, pk=str(app.id))

    assert resp.status_code == 500
    assert resp.data["error"] == "Internal server error"
    assert str(app.id) in caplog.text


def test_to_python_raises_validation_error_for_undecryptable_input():
    field = EncryptedJSONField()
    with pytest.raises(ValidationError):
        field.to_python("not-a-fernet-token-at-all")


def test_to_python_passes_through_none_and_dicts():
    field = EncryptedJSONField()
    assert field.to_python(None) is None
    assert field.to_python({"a": "b"}) == {"a": "b"}
