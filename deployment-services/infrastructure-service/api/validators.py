import ipaddress
import re

DATABASE_NAME_RE = re.compile(r'^[a-z][a-z0-9-]{2,30}$')


def validate_database_name(name: str) -> None:
    if not isinstance(name, str) or not DATABASE_NAME_RE.fullmatch(name):
        raise ValueError("Invalid database name")


MIN_EKS_PUBLIC_ACCESS_PREFIXLEN = 16

EKS_PUBLIC_ACCESS_CIDRS_GUIDANCE = (
    "EKS_PUBLIC_ACCESS_CIDRS is misconfigured: set it to a comma-separated list of CIDRs, "
    f"each narrower than /{MIN_EKS_PUBLIC_ACCESS_PREFIXLEN}, that may reach the cluster's "
    "public API endpoint (never 0.0.0.0/0 or an equivalent split, e.g. 0.0.0.0/1 + 128.0.0.0/1)."
)


def validate_eks_public_access_cidrs(cidrs) -> None:
    if not cidrs:
        raise ValueError(EKS_PUBLIC_ACCESS_CIDRS_GUIDANCE)
    for cidr in cidrs:
        try:
            network = ipaddress.ip_network(str(cidr), strict=True)
        except ValueError as exc:
            raise ValueError(EKS_PUBLIC_ACCESS_CIDRS_GUIDANCE) from exc
        if network.prefixlen < MIN_EKS_PUBLIC_ACCESS_PREFIXLEN:
            raise ValueError(EKS_PUBLIC_ACCESS_CIDRS_GUIDANCE)
