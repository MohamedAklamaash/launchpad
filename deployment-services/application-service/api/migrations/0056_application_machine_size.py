from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0055_build_context"),
    ]

    operations = [
        migrations.AddField(
            model_name="application",
            name="machine_size",
            field=models.CharField(blank=True, default="", max_length=40),
        ),
    ]
