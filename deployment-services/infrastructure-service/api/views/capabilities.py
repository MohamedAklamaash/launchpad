from api.cloud_providers.registry import provider_capabilities
from django.conf import settings
from rest_framework.decorators import api_view
from rest_framework.response import Response
from shared.buildpacks import capability as buildpacks_capability
from shared.enums.orchestrator import ComputeType
from shared.source_catalog import source_capability


@api_view(['GET'])
def list_capabilities(request):
    return Response({
        "providers": provider_capabilities(),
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
        "background_jobs": {"enabled": bool(settings.BACKGROUND_JOBS_ENABLED)},
        "demo_mode": bool(getattr(settings, "DEMO_MODE", False)),
        "preview_deployments": bool(getattr(settings, "PREVIEW_DEPLOYMENTS_ENABLED", False)),
        "fix_pull_requests": bool(getattr(settings, "FIX_PULL_REQUESTS_ENABLED", False)),
        "buildpacks": buildpacks_capability(),
        "source_providers": source_capability(bool(getattr(settings, "SOURCE_PROVIDERS_ENABLED", False))),
    })
