from django.db import migrations, models


def populate_names(apps, schema_editor):
    Infrastructure = apps.get_model('api', 'Infrastructure')
    for infra in Infrastructure.objects.filter(name__isnull=True):
        infra.name = f"infra-{str(infra.id)[:8]}"
        infra.save(update_fields=['name'])


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0004_application'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddField(
                    model_name='infrastructure',
                    name='name',
                    field=models.CharField(max_length=255, null=True, default=None),
                ),
            ],
            database_operations=[
                migrations.RunSQL(
                    sql="ALTER TABLE api_infrastructure ADD COLUMN IF NOT EXISTS name varchar(255) NULL",
                    reverse_sql="ALTER TABLE api_infrastructure DROP COLUMN IF EXISTS name",
                ),
            ],
        ),
        migrations.RunPython(populate_names, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='infrastructure',
            name='name',
            field=models.CharField(max_length=255),
        ),
    ]
