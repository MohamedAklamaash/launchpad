"""Where an application's source can live: the providers Launchpad can read a repository from.

One module so application-service (the registry of implementations), infrastructure-service
(`/capabilities`) and the dashboard read the same display data. GitLab and Bitbucket sit behind
`SOURCE_PROVIDERS_ENABLED` (off by default, read by both Django services); GitHub is always on.
Nothing here talks to a provider.
"""
import os
from dataclasses import dataclass

GITHUB = "github"
GITLAB = "gitlab"
BITBUCKET = "bitbucket"


@dataclass(frozen=True)
class TokenHelp:
    """What a user pastes to connect a provider, shown beside the token field."""
    token_label: str
    token_url: str
    scopes: tuple[str, ...]
    help: str
    supports_base_url: bool = False
    default_base_url: str | None = None
    username_label: str | None = None


@dataclass(frozen=True)
class OAuthConnect:
    """A provider connected through an OAuth round trip the platform already runs, not a pasted token.
    `path` is the dashboard-facing endpoint: POST starts the round trip, DELETE disconnects."""
    path: str


@dataclass(frozen=True)
class SourceProviderInfo:
    id: str
    label: str
    connect: TokenHelp | None = None
    oauth: OAuthConnect | None = None
    signin_flag: str | None = None


SOURCE_PROVIDERS = {
    GITHUB: SourceProviderInfo(GITHUB, "GitHub", oauth=OAuthConnect("/api/user/github/link")),
    GITLAB: SourceProviderInfo(
        GITLAB, "GitLab",
        signin_flag="GITLAB_SIGNIN_ENABLED",
        connect=TokenHelp(
            token_label="Access token",
            token_url="https://gitlab.com/-/user_settings/personal_access_tokens",
            scopes=("read_api", "read_repository"),
            help=(
                "A personal, project or group access token with the read_api and read_repository scopes. "
                "For Launchpad to add the push webhook itself the token needs the Maintainer role on the "
                "project; otherwise Launchpad shows the webhook URL and secret to add by hand."
            ),
            supports_base_url=True,
            default_base_url="https://gitlab.com",
        ),
    ),
    BITBUCKET: SourceProviderInfo(
        BITBUCKET, "Bitbucket",
        signin_flag="BITBUCKET_SIGNIN_ENABLED",
        connect=TokenHelp(
            token_label="Access token or API token",
            token_url="https://id.atlassian.com/manage-profile/security/api-tokens",
            scopes=("read:repository:bitbucket", "read:webhook:bitbucket", "write:webhook:bitbucket"),
            help=(
                "A repository or workspace access token (paste it alone), or an Atlassian API token "
                "(then also fill in your Atlassian account email). It needs permission to read repositories "
                "and to manage webhooks."
            ),
            username_label="Atlassian account email (only for an API token)",
        ),
    ),
}


def enabled_source_provider_ids(flag: bool) -> tuple[str, ...]:
    return tuple(SOURCE_PROVIDERS) if flag else (GITHUB,)


def _oauth_connect(info: SourceProviderInfo) -> OAuthConnect | None:
    """GitLab and Bitbucket gain a sign-in connection when the platform turns their sign-in on
    (the same `<PROVIDER>_SIGNIN_ENABLED` flag as auth-service); the pasted token stays beside it."""
    if info.oauth is not None:
        return info.oauth
    if info.signin_flag and os.environ.get(info.signin_flag, "").strip().lower() == "true":
        return OAuthConnect(f"/api/user/oauth/{info.id}/link")
    return None


def source_capability(flag: bool) -> list[dict]:
    out = []
    for pid in enabled_source_provider_ids(flag):
        info = SOURCE_PROVIDERS[pid]
        connect = info.connect
        oauth = _oauth_connect(info)
        out.append({
            "id": info.id,
            "label": info.label,
            "oauth": None if oauth is None else {"path": oauth.path},
            "connect": None if connect is None else {
                "token_label": connect.token_label,
                "token_url": connect.token_url,
                "scopes": list(connect.scopes),
                "help": connect.help,
                "supports_base_url": connect.supports_base_url,
                "default_base_url": connect.default_base_url,
                "username_label": connect.username_label,
            },
        })
    return out
