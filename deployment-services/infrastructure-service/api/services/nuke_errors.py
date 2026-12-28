from botocore.exceptions import ClientError

_ACCESS_DENIED_CODES = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}


class PolicyRefreshRequiredForNuke(RuntimeError):
    pass


def is_access_denied(error: ClientError) -> bool:
    return error.response.get("Error", {}).get("Code", "") in _ACCESS_DENIED_CODES


def _raise_if_access_denied(error: ClientError):
    code = error.response.get("Error", {}).get("Code", "")
    if code in _ACCESS_DENIED_CODES:
        raise PolicyRefreshRequiredForNuke(
            f"AWS denied {error.response.get('Error', {}).get('Message', code)} — "
            "re-run the Refresh policy script for this infrastructure and retry."
        ) from error
