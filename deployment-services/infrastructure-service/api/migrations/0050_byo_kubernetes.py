# Choices only: adds the bring-your-own Kubernetes provider ("byo") and compute type ("byo_k8s").

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("api", "0049_vm_compute_types"),
    ]

    operations = [
        migrations.AlterField(
            model_name="infrastructure",
            name="cloud_provider",
            field=models.CharField(
                choices=[
                    ("aws", "Aws"),
                    ("azure", "Azure"),
                    ("gcp", "Gcp"),
                    ("byo", "Byo"),
                    ("digital_ocean", "Digital Ocean"),
                    ("alibaba_cloud", "Alibaba Cloud"),
                ],
                max_length=30,
            ),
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
                    ("ec2", "Ec2"),
                    ("gce", "Gce"),
                    ("azure_vm", "Azure Vm"),
                    ("byo_k8s", "Byo K8S"),
                ],
                default="ecs_fargate",
                max_length=30,
            ),
        ),
    ]
