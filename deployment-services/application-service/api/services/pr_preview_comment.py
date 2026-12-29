import logging

import requests
from aws.github_source import (
    GITHUB_API_BASE,
    get_github_token_for_application,
    parse_owner_repo,
)

from api.models.pr_preview import PullRequestPreview
from api.sources.registry import provider_for_application

logger = logging.getLogger(__name__)

COMMENT_TIMEOUT_SECONDS = 10


def post_preview_comment(app) -> None:
    """Tells the pull request where its preview is, once, with the token the application owner
    already connected for builds. Never raises: a missing token or a GitHub error only skips it."""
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
    if not provider_for_application(preview.parent).comments_on_pull_requests:
        return
    token = get_github_token_for_application(preview.parent)
    if not token:
        logger.info("Preview %s: the owner has no GitHub token; not commenting", app.id)
        return
    owner, repo = parse_owner_repo(preview.parent.project_remote_url)
    response = requests.post(
        f"{GITHUB_API_BASE}/repos/{owner}/{repo}/issues/{preview.pr_number}/comments",
        json={"body": _body(url)},
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
        timeout=COMMENT_TIMEOUT_SECONDS,
    )
    if response.status_code != 201:
        logger.info("Preview %s: GitHub answered %s to the comment; skipping", app.id, response.status_code)
        return
    comment_id = response.json().get("id")
    if isinstance(comment_id, int):
        PullRequestPreview.objects.filter(id=preview.id).update(comment_id=comment_id)


def _body(url: str) -> str:
    return (
        f"Preview of this pull request: {url}\n\n"
        "It is a separate deployment in your own cloud account and is removed when this pull request "
        "closes, or after a few days without new commits."
    )
