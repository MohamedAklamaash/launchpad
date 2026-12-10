import re

from django.conf import settings

_PRINCIPAL_ARN_RE = re.compile(r"^arn:aws:iam::(\d{12}):user/([^/]+)$")


def platform_account_and_user() -> tuple[str, str]:
    arn = settings.LAUNCHPAD_PLATFORM_PRINCIPAL_ARN
    match = _PRINCIPAL_ARN_RE.match(arn)
    if not match:
        raise ValueError(
            f"LAUNCHPAD_PLATFORM_PRINCIPAL_ARN is not a user ARN of the form "
            f"arn:aws:iam::<account>:user/<name>: {arn!r}"
        )
    return match.group(1), match.group(2)
