from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0037_nuke_run"),
    ]

    operations = [
        migrations.AddField(
            model_name="infrastructure",
            name="cfn_stack_name",
            field=models.CharField(blank=True, max_length=128, null=True),
        ),
        migrations.AddField(
            model_name="infrastructure",
            name="onboarding_method",
            field=models.CharField(
                choices=[("script", "Script"), ("cloudformation", "Cloudformation")],
                default="script",
                max_length=20,
            ),
        ),
    ]
