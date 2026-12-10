import ipaddress
import re

_LDH_LABEL_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
MAX_HOSTNAME_LENGTH = 253
MAX_LABEL_LENGTH = 63


class InvalidHostnameError(ValueError):
    pass


def validate_hostname_syntax(hostname: str) -> None:
    if len(hostname) > MAX_HOSTNAME_LENGTH:
        raise InvalidHostnameError(f"{hostname!r} exceeds {MAX_HOSTNAME_LENGTH} characters.")
    if "*" in hostname:
        raise InvalidHostnameError(f"{hostname!r} contains a wildcard, which is not a claimable hostname.")

    labels = hostname.split(".")
    if len(labels) < 2:
        raise InvalidHostnameError(f"{hostname!r} must have at least two labels.")
    for label in labels:
        if len(label) > MAX_LABEL_LENGTH:
            raise InvalidHostnameError(f"label {label!r} in {hostname!r} exceeds {MAX_LABEL_LENGTH} characters.")
        if not _LDH_LABEL_RE.match(label):
            raise InvalidHostnameError(f"label {label!r} in {hostname!r} is not a valid LDH label.")

    if labels[-1].isdigit():
        raise InvalidHostnameError(f"{hostname!r} has an all-numeric top-level label, not a valid TLD.")

    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        raise InvalidHostnameError(f"{hostname!r} is an IP address literal, not a hostname.")
