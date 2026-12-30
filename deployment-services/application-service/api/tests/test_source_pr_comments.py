# ruff: noqa: F811
"""The preview comment goes through the source provider port: GitHub issue comment, GitLab merge
request note, Bitbucket pull request comment. Fake servers speak each provider's REST shape."""
import pytest

from api.tests.source_fakes import BITBUCKET_TOKEN, GITLAB_TOKEN
from api.tests.test_source_providers import (  # noqa: F401  (fixtures)
    bitbucket,
    bitbucket_connected,
    connect,
    gitlab,
    gitlab_connected,
    make_app,
    prod_mode_with_flag,
    test_hosts,
    user,
)


def preview_of(parent, number, url="https://shop-pr.example.test"):
    from api.models.application import Application
    from api.models.pr_preview import PullRequestPreview

    child = Application.objects.create(
        name=f"{parent.name}-pr-{number}", user=parent.user, infrastructure=parent.infrastructure,
        source_provider=parent.source_provider, project_remote_url=parent.project_remote_url,
        project_branch="feature", project_commit_hash="a" * 40, port=3000, deployment_url=url,
    )
    return PullRequestPreview.objects.create(
        application=child, parent=parent, pr_number=number, head_sha="a" * 40, expires_at="2099-01-01T00:00:00Z",
    ), child


@pytest.mark.django_db
def test_a_gitlab_merge_request_gets_one_note_with_the_owners_token(user, gitlab):
    from api.services.pr_preview_comment import post_preview_comment

    gitlab_connected(user, gitlab)
    parent = make_app(user, "gitlab", f"{gitlab.base}/acme/shop")
    preview, child = preview_of(parent, 5)

    post_preview_comment(child)
    post_preview_comment(child)

    [call] = gitlab.calls("POST", "/api/v4/projects/acme/shop/merge_requests/5/notes")
    assert call["headers"]["authorization"] == f"Bearer {GITLAB_TOKEN}"
    assert b"https://shop-pr.example.test" in call["body"]
    preview.refresh_from_db()
    assert preview.comment_id == 301


@pytest.mark.django_db
def test_a_bitbucket_pull_request_gets_one_comment_with_the_owners_token(user, bitbucket):
    from api.services.pr_preview_comment import post_preview_comment

    bitbucket_connected(user)
    parent = make_app(user, "bitbucket", f"{bitbucket.base}/acme/shop")
    preview, child = preview_of(parent, 3)

    post_preview_comment(child)
    post_preview_comment(child)

    [call] = bitbucket.calls("POST", "/2.0/repositories/acme/shop/pullrequests/3/comments")
    assert call["headers"]["authorization"] == f"Bearer {BITBUCKET_TOKEN}"
    assert b'"raw"' in call["body"] and b"https://shop-pr.example.test" in call["body"]
    preview.refresh_from_db()
    assert preview.comment_id == 401


@pytest.mark.django_db
def test_no_connection_or_a_provider_error_skips_the_comment_without_raising(user, gitlab):
    from api.services.pr_preview_comment import post_preview_comment

    parent = make_app(user, "gitlab", f"{gitlab.base}/acme/shop")
    _, child = preview_of(parent, 5)
    post_preview_comment(child)
    assert gitlab.calls("POST", "/api/v4/projects") == []

    gitlab_connected(user, gitlab)
    other, other_child = preview_of(parent, 6)
    post_preview_comment(other_child)
    other.refresh_from_db()
    assert other.comment_id is None
