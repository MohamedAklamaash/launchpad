import logging

from api.models.pr_preview import PullRequestPreview
from api.sources.registry import provider_for_application

logger = logging.getLogger(__name__)


def post_preview_comment(app) -> None:
    """Tells the pull request where its preview is, once, through its source provider, with the token the
    application owner already connected. Never raises: a missing token or a provider error only skips it."""
    try:
        _post_once(app)
    except Exception as e:
        logger.warning("Preview %s: could not comment on the pull request (%s)", app.id, type(e).__name__)


def _post_once(app) -> None:
    preview = (
        PullRequestPreview.objects.select_related("application__infrastructure", "parent__user")
        .filter(application_id=app.id).first()
    )
    if preview is None or preview.comment_id:
        return
    url = preview.application.deployment_url
    if not url or preview.application.infrastructure.is_mock:
        return
    provider = provider_for_application(preview.parent)
    if not provider.comments_on_pull_requests:
        return
    comment_id = provider.comment_on_pull_request(preview.parent, preview.pr_number, _body(url))
    if comment_id is not None:
        PullRequestPreview.objects.filter(id=preview.id).update(comment_id=comment_id)


def _body(url: str) -> str:
    return (
        f"Preview of this pull request: {url}\n\n"
        "It is a separate deployment in your own cloud account and is removed when this pull request "
        "closes, or after a few days without new commits."
    )
