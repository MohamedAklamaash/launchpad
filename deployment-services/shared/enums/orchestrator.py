from django.db import models


class ComputeType(models.TextChoices):
    ECS_FARGATE = "ecs_fargate"
    EKS = "eks"
    GKE_AUTOPILOT = "gke_autopilot"
    CLOUD_RUN = "cloud_run"
    AKS = "aks"
    CONTAINER_APPS = "container_apps"
    EC2 = "ec2"
    GCE = "gce"
    AZURE_VM = "azure_vm"
    BYO_K8S = "byo_k8s"


class OnboardingMethod(models.TextChoices):
    SCRIPT = "script"
    CLOUDFORMATION = "cloudformation"
