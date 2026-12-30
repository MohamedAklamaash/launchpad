from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("api", "0063_source_providers")]

    operations = [
        migrations.AddField(
            model_name="sourcecredential",
            name="token_kind",
            field=models.CharField(default="pasted", max_length=8),
        ),
        migrations.AddField(
            model_name="sourcecredential",
            name="sealed_refresh_token",
            field=models.TextField(blank=True, default=""),
        ),
        migrations.AddField(
            model_name="sourcecredential",
            name="expires_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="sourcecredential",
            name="status",
            field=models.CharField(default="active", max_length=16),
        ),
    ]
