from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0045_organization_id_not_null"),
    ]

    operations = [
        migrations.AddField(
            model_name="infrastructure",
            name="provider_identity",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="infrastructure",
            name="region",
            field=models.CharField(blank=True, max_length=32, null=True),
        ),
        migrations.AlterField(
            model_name="infrastructure",
            name="compute_type",
            field=models.CharField(
                choices=[
                    ("ecs_fargate", "Ecs Fargate"),
                    ("eks", "Eks"),
                    ("gke_autopilot", "Gke Autopilot"),
                    ("cloud_run", "Cloud Run"),
                    ("aks", "Aks"),
                    ("container_apps", "Container Apps"),
                ],
                default="ecs_fargate",
                max_length=30,
            ),
        ),
    ]
