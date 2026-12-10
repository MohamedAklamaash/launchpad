import re

DNS_LABEL_RE = re.compile(r"[0-9a-f]{16}")

VALIDATION_LEAF_RE = re.compile(r"_[0-9a-f]{8,64}")

VALIDATION_VALUE_SUFFIX = ".acm-validations.aws."

VALIDATION_VALUE_RE = re.compile(r"_[0-9a-f]{32}\.[a-z0-9]+\.acm-validations\.aws\.")


class InvalidDnsRecordError(ValueError):
    pass


def normalize_route53_name(name: str) -> str:
    denotted = name.removesuffix(".")
    return denotted.replace(r"\052", "*")


def denormalize_for_route53(name: str) -> str:
    escaped = name.replace("*", r"\052")
    return escaped if escaped.endswith(".") else f"{escaped}."


def _labels_of(base_domain: str) -> int:
    return len(base_domain.strip(".").split("."))


def validate_dns_label(label: str) -> str:
    if not label or not DNS_LABEL_RE.fullmatch(label):
        raise InvalidDnsRecordError(f"{label!r} is not a valid dns_label")
    return label


def edge_record_name(label: str, base_domain: str) -> str:
    return f"edge.{validate_dns_label(label)}.{base_domain}"


def wildcard_record_name(label: str, base_domain: str) -> str:
    return f"*.{validate_dns_label(label)}.{base_domain}"


def assert_owned_record_name(name: str, label: str, base_domain: str, *, kind: str) -> None:
    validate_dns_label(label)
    if kind == "edge":
        expected = edge_record_name(label, base_domain)
        if name != expected:
            raise InvalidDnsRecordError(f"edge record name {name!r} != expected {expected!r}")
    elif kind == "wildcard":
        expected = wildcard_record_name(label, base_domain)
        if name != expected:
            raise InvalidDnsRecordError(f"wildcard record name {name!r} != expected {expected!r}")
    elif kind == "validation":
        suffix = f".{label}.{base_domain}"
        if not name.endswith(suffix):
            raise InvalidDnsRecordError(f"validation record name {name!r} not under {suffix!r}")
        leaf = name[: -len(suffix)]
        if not VALIDATION_LEAF_RE.fullmatch(leaf):
            raise InvalidDnsRecordError(f"validation record leaf {leaf!r} is not ACM-shaped")
    else:
        raise InvalidDnsRecordError(f"unknown record kind {kind!r}")


def elb_hostname_pattern(region: str) -> re.Pattern:
    escaped_region = re.escape(region)
    return re.compile(
        rf"(dualstack\.)?[a-z0-9-]+\.{escaped_region}\.elb\.amazonaws\.com\.?"
    )


def assert_valid_edge_target(value: str, region: str) -> None:
    if not elb_hostname_pattern(region).fullmatch(value):
        raise InvalidDnsRecordError(
            f"edge target {value!r} is not an ELB hostname in region {region!r}"
        )


def assert_valid_validation_value(value: str) -> None:
    if not VALIDATION_VALUE_RE.fullmatch(value):
        raise InvalidDnsRecordError(
            f"ACM validation value {value!r} does not match the expected shape "
            f"(_<32 hex>.<alnum>{VALIDATION_VALUE_SUFFIX})"
        )


def assert_two_labels_below_apex(name: str, base_domain: str) -> None:
    if not name.endswith(f".{base_domain}"):
        raise InvalidDnsRecordError(f"{name!r} is not under the platform zone {base_domain!r}")
    remainder = name[: -len(f".{base_domain}")]
    if remainder == "" or "." not in remainder:
        raise InvalidDnsRecordError(f"{name!r} is not at least two labels below the zone apex")
