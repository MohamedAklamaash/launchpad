"""Shared plumbing of the GitLab and Bitbucket providers: one HTTP call that turns every failure
into a SourceLookupError with a stable code, the demo-mode switch, and the archive download."""
import json
import logging
import os
from pathlib import Path

import requests
from aws import github_source
from shared.mode import is_dev_mode

from api.common.envs.application import app_config
from api.sources import safe_http
from api.sources.port import SourceFetchError, SourceLookupError

logger = logging.getLogger(__name__)

API_TIMEOUT = (10, 20)
ARCHIVE_TIMEOUT = (10, 60)


def demo_mode() -> bool:
    return is_dev_mode(app_config.mode)


def call(label: str, method: str, url: str, *, headers=None, params=None, json=None, stream=False,
         timeout=API_TIMEOUT, connecting=False, data=None) -> requests.Response:
    try:
        response = safe_http.request(method, url, headers=headers, params=params, json=json,
                                     stream=stream, timeout=timeout, data=data)
    except safe_http.UnsafeUrlError as e:
        raise SourceLookupError("base_url_not_allowed", str(e), 400) from None
    except requests.RequestException as e:
        raise SourceLookupError("source_unreachable", f"Could not reach {label}: {type(e).__name__}") from None
    if response.status_code == 401 and connecting:
        response.close()
        raise SourceLookupError("invalid_token", f"{label} did not accept this token.", 400)
    if response.status_code == 401:
        response.close()
        raise SourceLookupError(
            "source_token_invalid", f"{label} no longer accepts the stored token. Connect {label} again.", 409,
        )
    if response.status_code == 429:
        response.close()
        raise SourceLookupError("source_rate_limited", f"{label} is rate limiting this account. Try again in a minute.", 429)
    return response


def json_body(label: str, response: requests.Response):
    try:
        raw = safe_http.read_capped(response, safe_http.DEFAULT_JSON_MAX_BYTES)
        return json.loads(raw)
    except (safe_http.UnsafeUrlError, ValueError):
        raise SourceLookupError("source_error", f"{label} returned a response Launchpad could not read") from None


def post_comment(label: str, url: str, headers: dict, body: dict) -> int | None:
    """POSTs a comment and returns its numeric id; None when the provider refused it. Lookup errors
    (unreachable, token no longer accepted) propagate for the caller to log."""
    response = call(label, "POST", url, headers=headers, json=body)
    if response.status_code != 201:
        logger.info("%s answered %s to a pull request comment; skipping", label, response.status_code)
        response.close()
        return None
    comment_id = json_body(label, response).get("id")
    return comment_id if isinstance(comment_id, int) and not isinstance(comment_id, bool) else None


def max_archive_bytes() -> int:
    return int(os.environ.get("PLATFORM_BUILDER_SOURCE_MAX_BYTES", str(github_source.DEFAULT_MAX_TARBALL_BYTES)))


def download_archive(label: str, url: str, headers: dict, dest_path, detail: str) -> str:
    """Streams the archive to `dest_path`, capped. Raises SourceFetchError."""
    try:
        response = call(label, "GET", url, headers=headers, stream=True, timeout=ARCHIVE_TIMEOUT)
    except SourceLookupError as e:
        raise SourceFetchError(str(e)) from None
    if response.status_code in (403, 404):
        response.close()
        raise SourceFetchError(f"Repository not found or no access ({detail})")
    if response.status_code != 200:
        status = response.status_code
        response.close()
        raise SourceFetchError(f"{label} archive download failed (status {status}) {detail}")
    dest = Path(dest_path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    cap, written = max_archive_bytes(), 0
    try:
        with open(dest, "wb") as f:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                written += len(chunk)
                if written > cap:
                    raise SourceFetchError(f"Source archive {detail} exceeded the {cap}-byte cap")
                f.write(chunk)
    except SourceFetchError:
        dest.unlink(missing_ok=True)
        raise
    except (requests.RequestException, safe_http.UnsafeUrlError):
        dest.unlink(missing_ok=True)
        raise SourceFetchError(f"Connection to {label} was interrupted {detail}") from None
    finally:
        response.close()
    return str(dest)


def mock_sha(application, ref):
    return github_source._mock_sha(application, ref)


def mock_archive(application, sha, dest_path) -> str:
    github_source._validate_sha(sha)
    return github_source._write_mock_tarball(Path(dest_path), application, sha)
