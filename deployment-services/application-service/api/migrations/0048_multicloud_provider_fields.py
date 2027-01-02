from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0047_application_webhook_status"),
    ]

    operations = [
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
