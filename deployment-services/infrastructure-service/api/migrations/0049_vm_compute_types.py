from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0048_policy_refresh_account_id_64"),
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
                    ("ec2", "Ec2"),
                    ("gce", "Gce"),
                    ("azure_vm", "Azure Vm"),
                ],
                default="ecs_fargate",
                max_length=30,
            ),
        ),
    ]
