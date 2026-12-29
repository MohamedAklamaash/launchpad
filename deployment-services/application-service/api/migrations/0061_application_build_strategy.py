from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0060_pr_previews"),
    ]

    operations = [
        migrations.AddField(
            model_name="application",
            name="build_strategy",
            field=models.CharField(
                choices=[
                    ("auto", "Dockerfile if present, otherwise buildpacks"),
                    ("dockerfile", "Dockerfile"),
                    ("buildpacks", "Buildpacks"),
                ],
                default="auto",
                max_length=16,
            ),
        ),
    ]
