import hashlib
import re
from uuid import uuid4

DNS_LABEL_RE = re.compile(r'^[a-z0-9]([-a-z0-9]*[a-z0-9])?$')
MAX_K8S_SLUG_LENGTH = 59
MAX_TARGET_GROUP_NAME_LENGTH = 32


def app_slug(name: str) -> str:
    return re.sub(r'[^a-z0-9._-]', '-', name.lower()).strip('-')


def image_tag(application) -> str:
    commit = (application.project_commit_hash or "").strip()
    if commit and commit.lower() not in ("none", "null"):
        return f"{app_slug(application.name)}-{commit[:12]}"
    return f"{app_slug(application.name)}-{uuid4().hex[:12]}"


def _resource_discriminator(*parts) -> str:
    seed = ":".join(str(p) for p in parts)
    return hashlib.sha256(seed.encode()).hexdigest()[:8]


def target_group_name(application) -> str:
    slug = re.sub(r'[^a-z0-9-]', '-', app_slug(application.name)).strip('-') or "app"
    digest = _resource_discriminator(application.infrastructure_id, application.id)
    suffix = f"-{digest}-tg"
    max_slug_len = MAX_TARGET_GROUP_NAME_LENGTH - len(suffix)
    return f"{slug[:max_slug_len]}{suffix}"


def ecs_log_group(slug: str) -> str:
    return f"/ecs/{slug}-task"


def new_ecs_log_group(application) -> str:
    slug = app_slug(application.name)
    digest = _resource_discriminator(application.infrastructure_id, application.id)
    return f"/ecs/{slug}-{digest}-task"


def ecs_log_group_for(application) -> str:
    return application.log_group_name or ecs_log_group(app_slug(application.name))


def ecs_task_family(slug: str) -> str:
    return f"{slug}-task"


def new_ecs_task_family(application) -> str:
    slug = app_slug(application.name)
    digest = _resource_discriminator(application.infrastructure_id, application.id)
    return f"{slug}-{digest}-task"


def ecs_task_family_for(application) -> str:
    return application.task_family or ecs_task_family(app_slug(application.name))


def require_k8s_safe_slug(name: str) -> str:
    slug = app_slug(name)
    if not DNS_LABEL_RE.match(slug) or len(slug) > MAX_K8S_SLUG_LENGTH:
        raise ValueError(
            f"Application name '{name}' is not deployable on Kubernetes: it must be at most "
            f"{MAX_K8S_SLUG_LENGTH} lowercase alphanumeric characters or hyphens"
        )
    return slug


def image_ref(registry_url: str, application_name: str, tag: str) -> str:
    """Image reference in an infrastructure's registry. A URL that already names a repository
    (ECR, Artifact Registry) gets the tag; a bare registry host (ACR) gets a per-app repository."""
    registry = registry_url.rstrip("/")
    if "/" in registry:
        return f"{registry}:{tag}"
    return f"{registry}/{app_slug(application_name)}:{tag}"
