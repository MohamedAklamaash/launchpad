import logging

from aws.ecr import ECRClient

from api.common.naming import app_slug, ecs_log_group_for, image_tag

logger = logging.getLogger(__name__)

ECR_BATCH_DELETE_LIMIT = 100


def leftovers_for(application) -> dict | None:
    """What a preview leaves behind that the deploy-time cleanup job does not cover: its exact
    log group and its exact image tags in the shared registry. None for an ordinary application."""
    if getattr(application, "pr_preview", None) is None:
        return None
    return {
        "log_group": None if application.runtime_refs else ecs_log_group_for(application),
        "image_tags": _own_image_tags(application),
    }


def delete_preview_leftovers(session, environment, leftovers: dict) -> None:
    """Runs after the preview's compute is gone and never raises: a log group or image that cannot be
    deleted now is a few cents of storage, never a reason to retry the job that removes the service."""
    log_group = leftovers.get("log_group")
    if log_group:
        _best_effort(f"delete log group {log_group}", _delete_log_group, session, log_group)
    tags = leftovers.get("image_tags") or []
    repository = _repository_name(environment)
    if tags and repository:
        _best_effort(f"delete image tags from {repository}", _delete_image_tags, session, repository, tags)


def _best_effort(what: str, action, *args) -> None:
    try:
        action(*args)
    except Exception:
        logger.warning(f"Preview cleanup could not {what}", exc_info=True)


def _own_image_tags(application) -> list[str]:
    from api.models.deployment import Deployment

    slug = app_slug(application.name)
    recorded = set(Deployment.objects.filter(application_id=application.id).values_list("image_tag", flat=True))
    candidates = recorded | {f"{slug}-latest", image_tag(application)}
    commit = (application.project_commit_hash or "").strip()
    if commit:
        candidates.add(f"{slug}-{commit}")
    shared = set(
        Deployment.objects.filter(image_tag__in=candidates).exclude(application_id=application.id)
        .values_list("image_tag", flat=True)
    )
    return sorted(tag for tag in candidates - shared if tag and tag.startswith(f"{slug}-"))


def _repository_name(environment) -> str | None:
    return ECRClient.repository_name_from_url(getattr(environment, "ecr_repository_url", None))


def _delete_log_group(session, name: str) -> None:
    client = session.client("logs")
    try:
        client.delete_log_group(logGroupName=name)
        logger.info(f"Deleted preview log group {name}")
    except client.exceptions.ResourceNotFoundException:
        logger.info(f"Preview log group {name} was already gone")


def _delete_image_tags(session, repository: str, tags: list[str]) -> None:
    client = ECRClient(session).client
    for start in range(0, len(tags), ECR_BATCH_DELETE_LIMIT):
        batch = tags[start:start + ECR_BATCH_DELETE_LIMIT]
        try:
            client.batch_delete_image(repositoryName=repository, imageIds=[{"imageTag": t} for t in batch])
            logger.info(f"Deleted {len(batch)} preview image tag(s) from {repository}")
        except client.exceptions.RepositoryNotFoundException:
            logger.info(f"Registry {repository} is already gone")
            return
