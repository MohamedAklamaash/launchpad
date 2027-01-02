from api.sources import safe_http
from api.sources.port import SourceLookupError

MAX_FILE_BYTES = 256 * 1024
FIX_BRANCH_PREFIX = "launchpad/fix-"


def fix_branch(fix_id: str) -> str:
    return f"{FIX_BRANCH_PREFIX}{fix_id}"


def refused_write(label: str, status: int, what: str) -> SourceLookupError:
    if status in (401, 403, 404):
        return SourceLookupError(
            "fix_no_push_access", f"{label} refused to {what}: this account cannot push to the repository.", 403,
        )
    return SourceLookupError(
        "fix_push_refused", f"{label} refused to {what} (status {status}). A branch rule on the repository may forbid it.", 409,
    )


def read_text(response) -> str | None:
    if response.status_code != 200:
        response.close()
        return None
    try:
        return safe_http.read_capped(response, MAX_FILE_BYTES).decode("utf-8", errors="replace")
    except safe_http.UnsafeUrlError:
        return None


def expect(label: str, response, ok: tuple[int, ...], what: str):
    if response.status_code in ok:
        return response
    status = response.status_code
    response.close()
    raise refused_write(label, status, what)
