import logging
import re
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from shared.cloud_catalog import MACHINE, compute_sizing, default_machine_size

from api.common.naming import MAX_K8S_SLUG_LENGTH, app_slug
from api.messaging.producer.producer import ApplicationEventProducer
from api.models.application import Application
from api.models.infrastructure import Infrastructure
from api.models.pr_preview import PullRequestPreview
from api.serializers.application import MANAGED_DEFAULT_CPU, MANAGED_DEFAULT_MEMORY
from api.services.application_service import (
    ApplicationService,
    DeploymentInProgressError,
)
from api.services.deploy_quota import charge_preview_quota
from api.services.deployment_queue import DeploymentQueue
from api.services.exit_enforcement import (
    InfrastructureBlockedError,
    require_accepts_changes,
)
from api.services.pr_preview_envs import preview_envs_from_parent
from api.services.pr_preview_event import (
    PullRequestEvent,
    has_buildable_head,
    targets_connected_repo,
)

logger = logging.getLogger(__name__)

BUILD_SETTINGS = ("dockerfile_path", "build_context", "port", "build_command", "start_command", "install_command")


@dataclass(frozen=True)
class PreviewOutcome:
    status: str
    reason: str | None = None
    application_id: str | None = None


def ignored(reason: str) -> PreviewOutcome:
    return PreviewOutcome("ignored", reason)


def previews_enabled() -> bool:
    return bool(settings.PREVIEW_DEPLOYMENTS_ENABLED)


def preview_cap(parent: Application) -> int:
    return max(1, min(int(parent.preview_max_concurrent or 1), settings.PREVIEW_DEPLOYMENTS_MAX_CEILING))


def preview_name(parent_name: str, number: int) -> str:
    suffix = f"-pr-{number}"
    base = re.sub(r"[^a-z0-9-]", "-", app_slug(parent_name))[: MAX_K8S_SLUG_LENGTH - len(suffix)]
    return f"{base.strip('-')}{suffix}"


def new_expiry():
    return timezone.now() + timedelta(hours=settings.PREVIEW_DEPLOYMENTS_TTL_HOURS)


def refusal_reason(parent: Application, event: PullRequestEvent) -> str | None:
    if not previews_enabled():
        return "preview deployments are not enabled on this platform"
    if not parent.preview_deployments:
        return "preview deployments are off for this application"
    if getattr(parent, "pr_preview", None) is not None:
        return "a preview cannot have previews"
    if event.from_fork:
        return "pull request is from a fork"
    if not targets_connected_repo(event, parent):
        return "pull request is not on the connected repository"
    if event.base_ref != parent.project_branch:
        return f"pull request does not target {parent.project_branch}"
    if not has_buildable_head(event):
        return "pull request head is not buildable"
    try:
        require_accepts_changes(parent.infrastructure)
    except InfrastructureBlockedError as e:
        return str(e)
    return None


def handle_pull_request(parent: Application, event: PullRequestEvent) -> PreviewOutcome:
    if event.is_closing:
        return close_preview(parent, event.number)
    if not event.builds:
        return ignored(f"pull request action {event.action or 'unknown'} does not build a preview")
    reason = refusal_reason(parent, event)
    if reason:
        return ignored(reason)
    return _open_or_sync(parent, event)


def _open_or_sync(parent: Application, event: PullRequestEvent) -> PreviewOutcome:
    with transaction.atomic():
        Infrastructure.objects.select_for_update().get(id=parent.infrastructure_id)
        existing = (
            PullRequestPreview.objects.select_related("application")
            .filter(parent=parent, pr_number=event.number).first()
        )
        if existing is None and PullRequestPreview.objects.filter(parent=parent).count() >= preview_cap(parent):
            return ignored(f"preview limit reached ({preview_cap(parent)} open previews for this application)")
        charge_preview_quota(application_id=parent.id, organization_id=parent.organization_id)
        try:
            preview_app = _sync(existing, event) if existing else _create(parent, event)
        except ValueError as e:
            return ignored(str(e))
    _announce_created(preview_app, created=existing is None)
    DeploymentQueue.enqueue_deployment(str(preview_app.id), str(preview_app.infrastructure_id), source="webhook")
    return PreviewOutcome("accepted", application_id=str(preview_app.id))


def _create(parent: Application, event: PullRequestEvent) -> Application:
    infra = parent.infrastructure
    name = preview_name(parent.name, event.number)
    ApplicationService._reserve_slug(infra, name)
    cpu, memory, machine = _smallest_shape(infra)
    ApplicationService._validate_compute_shape(infra, cpu, memory)
    app = Application.objects.create(
        name=name, description=f"Preview of pull request #{event.number}",
        user_id=parent.user_id, infrastructure=infra, organization_id=parent.organization_id,
        source_provider=parent.source_provider, project_remote_url=parent.project_remote_url,
        project_branch=event.head_ref,
        project_commit_hash=event.head_sha,
        alloted_cpu=cpu, alloted_memory=memory, machine_size=machine,
        attached_database_ids=_preview_databases(parent),
        **{field: getattr(parent, field) for field in BUILD_SETTINGS},
    )
    _copy_envs(app, parent)
    PullRequestPreview.objects.create(
        application=app, parent=parent, pr_number=event.number, pr_title=event.title,
        pr_url=_pull_request_url(parent, event.number), head_sha=event.head_sha, expires_at=new_expiry(),
        dropped_env_keys=_dropped(parent),
    )
    return app


def _sync(preview: PullRequestPreview, event: PullRequestEvent) -> Application:
    app = preview.application
    app.project_branch, app.project_commit_hash, app.auto_deploy_paused = event.head_ref, event.head_sha, False
    app.save(update_fields=["project_branch", "project_commit_hash", "auto_deploy_paused"])
    preview.pr_title, preview.head_sha, preview.expires_at = event.title, event.head_sha, new_expiry()
    preview.save(update_fields=["pr_title", "head_sha", "expires_at", "updated_at"])
    return app


def _smallest_shape(infra) -> tuple[float, float, str]:
    if compute_sizing(infra.compute_type) == MACHINE:
        size = default_machine_size(infra.compute_type)
        return size.vcpu, size.memory_gb, size.id
    return MANAGED_DEFAULT_CPU, MANAGED_DEFAULT_MEMORY, ""


def _preview_databases(parent: Application) -> list:
    ids = parent.preview_database_ids or []
    if not ids:
        return []
    try:
        return ApplicationService._validated_database_ids(parent.infrastructure_id, ids)
    except ValueError:
        logger.warning("Preview databases of %s are no longer valid; previews get none", parent.id)
        return []


def _dropped(parent: Application) -> list[str]:
    return preview_envs_from_parent(parent.envs)[1]


def _copy_envs(app: Application, parent: Application) -> None:
    app.envs, _ = preview_envs_from_parent(parent.envs)
    app.save(update_fields=["envs"])


def _pull_request_url(parent: Application, number: int) -> str:
    from api.sources.registry import provider_for_application

    provider = provider_for_application(parent)
    return provider.pull_request_url(provider.parse_repo(parent.project_remote_url), number)


def _announce_created(app: Application, created: bool) -> None:
    if not created:
        return
    try:
        ApplicationEventProducer.publish_application_created(
            app.id, app.infrastructure_id, app.name, app.user_id,
            alloted_cpu=app.alloted_cpu, alloted_memory=app.alloted_memory,
        )
    except Exception:
        logger.warning("Could not publish application.created for preview %s", app.id, exc_info=True)


def prepare_for_deploy(app: Application) -> bool:
    """Re-reads the parent's settings just before a preview builds: False when the preview must not
    deploy any more (feature switched off, parent gone), so a stale queued job cannot spend money."""
    preview = getattr(app, "pr_preview", None)
    if preview is None:
        return True
    parent = preview.parent
    if not previews_enabled() or not parent.preview_deployments:
        return False
    for field in BUILD_SETTINGS:
        setattr(app, field, getattr(parent, field))
    app.attached_database_ids = _preview_databases(parent)
    app.envs, dropped = preview_envs_from_parent(parent.envs)
    app.save(update_fields=[*BUILD_SETTINGS, "attached_database_ids", "envs"])
    preview.dropped_env_keys = dropped
    preview.save(update_fields=["dropped_env_keys", "updated_at"])
    return True


def close_preview(parent: Application, number: int) -> PreviewOutcome:
    preview = PullRequestPreview.objects.select_related("application").filter(parent=parent, pr_number=number).first()
    if preview is None:
        return ignored("no preview for this pull request")
    app_id = str(preview.application_id)
    if not teardown_preview(preview):
        return PreviewOutcome("removed", reason="a deploy is running; the preview is removed when it ends", application_id=app_id)
    return PreviewOutcome("removed", application_id=app_id)


def teardown_preview(preview: PullRequestPreview) -> bool:
    """Deletes the preview application and queues removal of everything it created. False when a
    deploy holds its lock: the preview is marked expired so the reaper retries it."""
    try:
        ApplicationService().teardown_application(preview.application)
    except DeploymentInProgressError:
        PullRequestPreview.objects.filter(id=preview.id).update(expires_at=timezone.now())
        return False
    return True


def due_previews(now=None):
    now = now or timezone.now()
    due = PullRequestPreview.objects.select_related("application", "parent")
    if previews_enabled():
        due = due.filter(Q(expires_at__lte=now) | Q(parent__preview_deployments=False))
    return due


def reap_due_previews(now=None) -> dict:
    result = {"removed": 0, "deferred": 0, "failed": 0}
    for preview in due_previews(now):
        try:
            result["removed" if teardown_preview(preview) else "deferred"] += 1
        except Exception:
            logger.exception("Could not remove preview %s", preview.application_id)
            result["failed"] += 1
    return result
