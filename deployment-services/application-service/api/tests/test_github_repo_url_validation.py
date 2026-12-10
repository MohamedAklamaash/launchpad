"""project_remote_url must name a github.com repository by hostname, not by substring
(live E2E finding B6: `http://169.254.169.254/latest/github.com` was accepted)."""
import pytest

from api.serializers.application import is_github_repo_url

ACCEPTED = [
    "https://github.com/octocat/Hello-World",
    "https://github.com/octocat/Hello-World.git",
    "https://www.github.com/octocat/Hello-World/",
    "HTTPS://GitHub.com/Octocat/Repo",
    "ssh://git@github.com/octocat/repo.git",
    "git@github.com:octocat/repo.git",
    "git@github.com:octocat/repo",
]

REJECTED = [
    "http://169.254.169.254/latest/github.com",
    "https://evil.example/github.com/octocat/repo",
    "https://github.com.evil.example/octocat/repo",
    "https://evilgithub.com/octocat/repo",
    "https://github.com@evil.example/octocat/repo",
    "https://gitlab.com/octocat/repo",
    "https://github.com/octocat",
    "https://github.com/",
    "ftp://github.com/octocat/repo",
    "git@evil.example:octocat/repo.git",
    "git@github.com:octocat",
    "",
    "github.com",
]


@pytest.mark.parametrize("url", ACCEPTED)
def test_github_repository_urls_are_accepted(url):
    assert is_github_repo_url(url)


@pytest.mark.parametrize("url", REJECTED)
def test_non_github_or_incomplete_urls_are_rejected(url):
    assert not is_github_repo_url(url)


def test_create_serializer_rejects_a_url_that_only_mentions_github():
    from api.serializers.application import ApplicationCreateSerializer

    s = ApplicationCreateSerializer(data={
        "name": "probe-app",
        "infrastructure_id": "00000000-0000-0000-0000-000000000001",
        "project_remote_url": "http://169.254.169.254/latest/github.com",
    })
    assert not s.is_valid()
    assert "project_remote_url" in s.errors
