"""What the three providers' change calls share: how a refused write is named, and the cap on file reads."""
from api.sources import safe_http
from api.sources.port import SourceLookupError

MAX_FILE_BYTES = 256 * 1024
FIX_BRANCH_PREFIX = "launchpad/fix-"


def fix_branch(fix_id: str) -> str:
    return f"{FIX_BRANCH_PREFIX}{fix_id}"


def refused_write(label: str, status: int, what: str) -> SourceLookupError:
    """A write the provider answered with an error status: no access, or a rule such as a protected branch."""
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
    """The response when its status is one of `ok`; otherwise a SourceLookupError naming what failed."""
    if response.status_code in ok:
        return response
    status = response.status_code
    response.close()
    raise refused_write(label, status, what)
