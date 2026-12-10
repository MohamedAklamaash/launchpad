from api.services.provider_availability import compute_enabled, provider_available
from django.conf import settings
from rest_framework.decorators import api_view
from rest_framework.response import Response
from shared.cloud_catalog import capabilities
from shared.enums.orchestrator import ComputeType


@api_view(['GET'])
def list_capabilities(request):
    return Response({
        "providers": capabilities(available=provider_available, compute_enabled=compute_enabled),
        "compute_types": [
            {
                "value": ComputeType.ECS_FARGATE,
                "label": "ECS Fargate",
                "enabled": True,
            },
            {
                "value": ComputeType.EKS,
                "label": "Kubernetes",
                "enabled": bool(settings.EKS_ENABLED),
            },
        ],
        "demo_mode": bool(getattr(settings, "DEMO_MODE", False)),
    })
