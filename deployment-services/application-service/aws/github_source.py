import hashlib
import io
import logging
import os
import re
import tarfile
from pathlib import Path
from urllib.parse import urlparse

import boto3
import requests
from api.common.envs.application import app_config
from shared.mode import is_dev_mode
from shared.resilience.http_client import ResilientHttpClient

from aws.session import get_boto3_config

logger = logging.getLogger(__name__)

GITHUB_API_BASE = "https://api.github.com"
DEFAULT_MAX_TARBALL_BYTES = 500 * 1024 * 1024

_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_OWNER_REPO_SEGMENT_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_BUILD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_SCP_LIKE_RE = re.compile(r"^git@[^:/]+:(.+)$")


class SourceFetchError(Exception):
    pass


_github_http_client: ResilientHttpClient | None = None


def _github_client() -> ResilientHttpClient:
    global _github_http_client
    if _github_http_client is None:
        _github_http_client = ResilientHttpClient(name="GitHubSourceClient", base_url=GITHUB_API_BASE)
    return _github_http_client


def _github_api_timeout() -> float:
    return float(os.environ.get("GITHUB_SOURCE_API_TIMEOUT_SECONDS", "15"))


def _tarball_timeout() -> tuple[float, float]:
    connect = float(os.environ.get("GITHUB_SOURCE_TARBALL_CONNECT_TIMEOUT_SECONDS", "10"))
    read = float(os.environ.get("GITHUB_SOURCE_TARBALL_READ_TIMEOUT_SECONDS", "30"))
    return (connect, read)


def _max_tarball_bytes() -> int:
    return int(os.environ.get("PLATFORM_BUILDER_SOURCE_MAX_BYTES", str(DEFAULT_MAX_TARBALL_BYTES)))


def parse_owner_repo(remote_url: str) -> tuple[str, str]:
    if not remote_url or not remote_url.strip():
        raise SourceFetchError("Application has no project_remote_url configured")

    url = remote_url.strip()
    scp_match = _SCP_LIKE_RE.match(url)
    if scp_match:
        path = scp_match.group(1)
    else:
        normalized = url if "://" in url else f"https://{url}"
        path = urlparse(normalized).path

    path = path.strip("/").removesuffix(".git")

    parts = [p for p in path.split("/") if p]
    if len(parts) < 2:
        raise SourceFetchError("Could not parse a GitHub owner/repo from the configured remote URL")

    owner, repo = parts[-2], parts[-1]
    if not (_OWNER_REPO_SEGMENT_RE.match(owner) and _OWNER_REPO_SEGMENT_RE.match(repo)):
        raise SourceFetchError("Could not parse a GitHub owner/repo from the configured remote URL")
    return owner, repo


def get_github_token_for_application(application) -> str | None:
    try:
        user = application.user
    except Exception as e:
        logger.warning(f"Could not load application owner for GitHub token lookup: {e}")
        return None
    return get_github_token_for_user(user)


def get_github_token_for_user(user) -> str | None:
    """The user's GitHub OAuth token, unsealed; None when there is none or it cannot be opened."""
    metadata = getattr(user, "metadata", None)
    github = metadata.get("github") if isinstance(metadata, dict) else None
    stored = github.get("token") if isinstance(github, dict) else None
    if not stored or not isinstance(stored, str):
        return None

    from django.conf import settings
    from shared.crypto.github_token import GithubTokenCryptoError, open_token

    keys = settings.GITHUB_TOKEN_ENCRYPTION_KEYS
    try:
        token, needs_reseal = open_token(stored, keys)
    except GithubTokenCryptoError as e:
        logger.warning(
            "Stored GitHub token for user %s cannot be opened (%s); fetching without it",
            getattr(user, "id", None), e,
        )
        return None
    if needs_reseal:
        _reseal_github_token(user, metadata, github, token, keys)
    return token


def _reseal_github_token(user, metadata, github, token, keys) -> None:
    from shared.crypto.github_token import seal

    try:
        user.metadata = {**metadata, "github": {**github, "token": seal(token, keys)}}
        user.save(update_fields=["metadata"])
    except Exception as e:
        logger.warning(
            "Could not reseal the stored GitHub token for user %s: %s",
            getattr(user, "id", None), type(e).__name__,
        )


def _auth_headers(token: str | None) -> dict[str, str]:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"token {token}"
    return headers


def _http_error_message(e: requests.exceptions.HTTPError, detail: str) -> str:
    status = e.response.status_code if e.response is not None else "unknown"
    return f"GitHub API returned status {status} {detail}"


def _retry_without_token(response, token, owner, repo) -> bool:
    """A stored GitHub token the user has since revoked or that expired makes GitHub answer 401 even
    for a public repository. Fall back to an anonymous request once: a public repository then works,
    a private one answers 404 and the caller reports "not found or no access"."""
    if token is None or response is None or response.status_code != 401:
        return False
    logger.warning(
        "GitHub rejected the stored token (401) for %s/%s; retrying the request without it",
        owner, repo,
    )
    return True


def _validate_sha(sha: str) -> None:
    if not isinstance(sha, str) or not _SHA_RE.fullmatch(sha):
        raise SourceFetchError("Invalid commit SHA: must be exactly 40 lowercase hex characters")


def _mock_sha(application, ref: str | None) -> str:
    if ref and _SHA_RE.fullmatch(ref):
        return ref
    seed = f"{application.id}:{ref or getattr(application, 'project_branch', '') or ''}"
    return hashlib.sha256(seed.encode()).hexdigest()[:40]


def resolve_commit_sha(application, ref: str | None = None) -> str:
    if is_dev_mode(app_config.mode):
        return _mock_sha(application, ref)

    owner, repo = parse_owner_repo(application.project_remote_url)
    target_ref = ref or getattr(application, "project_branch", None)
    if not target_ref:
        raise SourceFetchError("No ref or branch configured to resolve a commit SHA")

    token = get_github_token_for_application(application)

    detail = f"resolving {owner}/{repo}@{target_ref}"

    def _get(auth_token):
        return _github_client().get(
            f"/repos/{owner}/{repo}/commits/{target_ref}",
            headers=_auth_headers(auth_token),
            timeout=_github_api_timeout(),
            verify=True,
        )

    try:
        response = _get(token)
        if _retry_without_token(response, token, owner, repo):
            response = _get(None)
    except requests.exceptions.HTTPError as e:
        raise SourceFetchError(_http_error_message(e, detail)) from None
    except requests.exceptions.RequestException:
        raise SourceFetchError(f"Could not reach GitHub to resolve {owner}/{repo}@{target_ref}") from None

    if response.status_code == 404:
        raise SourceFetchError(f"Repository {owner}/{repo} not found or no access")
    if response.status_code == 422:
        raise SourceFetchError(f"Branch or commit '{target_ref}' not found in {owner}/{repo}")
    if response.status_code != 200:
        raise SourceFetchError(f"GitHub API returned status {response.status_code} {detail}")

    try:
        payload = response.json()
    except ValueError:
        raise SourceFetchError(f"GitHub API returned a non-JSON response {detail}") from None

    sha = (payload or {}).get("sha") or ""
    if not _SHA_RE.fullmatch(sha):
        raise SourceFetchError(f"GitHub API did not return a valid commit SHA {detail}")
    return sha


def _write_mock_tarball(dest: Path, application, sha: str) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    content = f"mock source for application {application.id} @ {sha}\n".encode()
    with tarfile.open(dest, "w:gz") as tar:
        info = tarfile.TarInfo(name="mock-source/README.mock")
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    return str(dest)


def fetch_source_tarball(application, sha: str, dest_path) -> str:
    _validate_sha(sha)
    dest = Path(dest_path)

    if is_dev_mode(app_config.mode):
        return _write_mock_tarball(dest, application, sha)

    owner, repo = parse_owner_repo(application.project_remote_url)
    token = get_github_token_for_application(application)
    detail = f"downloading {owner}/{repo}@{sha}"

    def _get(auth_token):
        return _github_client().get(
            f"/repos/{owner}/{repo}/tarball/{sha}",
            headers=_auth_headers(auth_token),
            stream=True,
            timeout=_tarball_timeout(),
            verify=True,
            allow_redirects=True,
        )

    try:
        response = _get(token)
        if _retry_without_token(response, token, owner, repo):
            response.close()
            response = _get(None)
    except requests.exceptions.HTTPError as e:
        raise SourceFetchError(_http_error_message(e, detail)) from None
    except requests.exceptions.RequestException:
        raise SourceFetchError(f"Could not reach GitHub to download {owner}/{repo}@{sha}") from None

    if response.status_code == 404:
        response.close()
        raise SourceFetchError(f"Repository {owner}/{repo} not found or no access")
    if response.status_code != 200:
        status = response.status_code
        response.close()
        raise SourceFetchError(f"GitHub tarball download for {owner}/{repo}@{sha} failed (status {status})")

    max_bytes = _max_tarball_bytes()
    dest.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    try:
        with open(dest, "wb") as f:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if not chunk:
                    continue
                written += len(chunk)
                if written > max_bytes:
                    raise SourceFetchError(
                        f"Source tarball for {owner}/{repo}@{sha} exceeded the {max_bytes}-byte cap"
                    )
                f.write(chunk)
    except SourceFetchError:
        dest.unlink(missing_ok=True)
        raise
    except requests.exceptions.RequestException:
        dest.unlink(missing_ok=True)
        raise SourceFetchError(f"Connection to GitHub was interrupted while {detail}") from None
    finally:
        response.close()

    return str(dest)


def _validate_build_id(build_id) -> str:
    safe = str(build_id).strip()
    if not _BUILD_ID_RE.fullmatch(safe):
        raise SourceFetchError("Invalid build id for source upload key")
    return safe


def _source_bucket() -> str:
    return source_bucket()


def source_bucket() -> str:
    bucket = os.environ.get("PLATFORM_BUILDER_SOURCE_BUCKET", "").strip()
    if not bucket:
        logger.error("Platform builder misconfigured: PLATFORM_BUILDER_SOURCE_BUCKET is not configured")
        raise SourceFetchError("Build service is temporarily unavailable")
    return bucket


def _source_prefix() -> str:
    return os.environ.get("PLATFORM_BUILDER_SOURCE_PREFIX", "sources").strip() or "sources"


def source_object_key(build_id) -> str:
    safe_build_id = _validate_build_id(build_id)
    return f"{_source_prefix()}/{safe_build_id}/source.tar.gz"


def docker_config_object_key(build_id) -> str:
    safe_build_id = _validate_build_id(build_id)
    return f"{_source_prefix()}/{safe_build_id}/docker-config.json"


def _build_platform_s3_client():
    return boto3.client(
        "s3",
        region_name=os.environ.get("PLATFORM_BUILDER_AWS_REGION", "us-east-1"),
        aws_access_key_id=app_config.aws_access_key_id,
        aws_secret_access_key=app_config.aws_secret_access_key,
        config=get_boto3_config(),
    )


def upload_source_for_build(tarball_path, build_id, s3_client=None) -> str:
    safe_build_id = _validate_build_id(build_id)
    bucket = _source_bucket()
    key = source_object_key(safe_build_id)
    s3_uri = f"s3://{bucket}/{key}"

    if is_dev_mode(app_config.mode):
        logger.info(f"MOCK source upload for build {safe_build_id} (no S3 call)")
        return s3_uri

    client = s3_client or _build_platform_s3_client()
    client.upload_file(str(tarball_path), bucket, key)
    return s3_uri
