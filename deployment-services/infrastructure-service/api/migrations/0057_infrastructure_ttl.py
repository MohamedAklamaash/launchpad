from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0056_nuke_run_report_token"),
    ]

    operations = [
        migrations.AddField(
            model_name="infrastructure", name="expires_at",
            field=models.DateTimeField(blank=True, db_index=True, null=True),
        ),
        migrations.AddField(
            model_name="infrastructure", name="ttl_warnings_sent", field=models.JSONField(blank=True, default=list),
        ),
        migrations.CreateModel(
            name="OrgTeardownPolicy",
            fields=[
                ("organization_id", models.UUIDField(primary_key=True, serialize=False)),
                ("default_ttl_hours", models.PositiveIntegerField(blank=True, null=True)),
                ("updated_by", models.UUIDField(blank=True, null=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"db_table": "org_teardown_policies"},
        ),
    ]
