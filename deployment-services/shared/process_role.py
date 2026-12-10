import os

DNS_WRITER_ROLE = "dns_writer"

PROCESS_ROLE_ENV_VAR = "LAUNCHPAD_PROCESS_ROLE"

PLATFORM_DNS_CREDENTIAL_ENV_VARS = (
    "PLATFORM_DNS_ACCESS_KEY_ID",
    "PLATFORM_DNS_SECRET_ACCESS_KEY",
)


def current_process_role() -> str:
    return os.environ.get(PROCESS_ROLE_ENV_VAR, "").strip().lower()


def is_dns_writer_role() -> bool:
    return current_process_role() == DNS_WRITER_ROLE


def assert_no_platform_dns_credentials(service_name: str) -> None:
    present = [name for name in PLATFORM_DNS_CREDENTIAL_ENV_VARS if os.environ.get(name)]
    if present:
        raise RuntimeError(
            f"{service_name}: refusing to start — platform DNS credential(s) present in "
            f"this process's environment but LAUNCHPAD_PROCESS_ROLE != {DNS_WRITER_ROLE!r}: "
            f"{', '.join(present)}"
        )
