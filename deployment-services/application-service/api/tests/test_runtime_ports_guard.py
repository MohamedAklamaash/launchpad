"""F10: provider-specific runtime decisions live in api/runtimes/ (one entry per catalog
provider). Nothing outside it may add a cloud_provider branch, and the existing ECS/EKS
compute branches (AWS internals) may not grow; lower a count when you move one behind a
runtime."""
import re
from pathlib import Path

import pytest

API = Path(__file__).resolve().parents[1]

PROVIDER_BRANCH = re.compile(
    r"CloudProvider\.(AWS|GCP|AZURE)|cloud_provider\s*(==|!=)|==\s*['\"](aws|gcp|azure)['\"]"
)
COMPUTE_BRANCH = re.compile(
    r"ComputeType\.(EKS|ECS_FARGATE|GKE_AUTOPILOT|CLOUD_RUN|AKS|CONTAINER_APPS)"
    r"|compute_type\s*(==|!=|in)\s*['\"(]"
)
COMPUTE_BRANCH_ALLOWED = {
    "common/host_url.py": 1, "management/commands/backfill_host_routing.py": 1, "models/infrastructure.py": 1,
    "serializers/application.py": 1, "services/app_metrics_service.py": 1,
    "services/application_deployment_service.py": 1, "services/application_service.py": 4,
    "services/deployment_eks.py": 1, "services/exit_inventory.py": 1, "services/owner_only.py": 1,
    "services/runtime_logs_service.py": 2,
}


def _counts(pattern):
    counts = {}
    for path in API.rglob("*.py"):
        rel = path.relative_to(API).as_posix()
        if rel.startswith(("tests/", "runtimes/", "migrations/")):
            continue
        hits = len(pattern.findall(path.read_text()))
        if hits:
            counts[rel] = hits
    return counts


@pytest.mark.parametrize("pattern,allowed", [(PROVIDER_BRANCH, {}), (COMPUTE_BRANCH, COMPUTE_BRANCH_ALLOWED)],
                         ids=["provider", "compute"])
def test_no_new_provider_or_compute_branches_outside_runtimes(pattern, allowed):
    grown = {f: n for f, n in _counts(pattern).items() if n > allowed.get(f, 0)}
    assert not grown, f"branching outside api/runtimes/: {grown}. Route it through api/runtimes/registry.py."
