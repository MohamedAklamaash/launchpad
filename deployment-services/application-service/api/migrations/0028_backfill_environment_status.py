from django.db import migrations

_FORWARD = {"READY": "ACTIVE", "FAILED": "ERROR"}
_BACKWARD = {"ACTIVE": "READY", "ERROR": "FAILED"}


def _remap(apps, mapping):
    Environment = apps.get_model("api", "Environment")
    for old, new in mapping.items():
        Environment.objects.filter(status=old).update(status=new)


def forwards(apps, schema_editor):
    _remap(apps, _FORWARD)


def backwards(apps, schema_editor):
    _remap(apps, _BACKWARD)


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0027_app_name_unique_per_infra'),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
