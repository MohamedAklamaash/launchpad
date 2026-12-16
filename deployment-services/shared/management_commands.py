import os

NON_SERVING_COMMANDS = frozenset(
    {
        "migrate",
        "makemigrations",
        "collectstatic",
        "check",
        "shell",
        "test",
        "apply_dns_writer_grants",
        "inspect_dlq",
        "reconcile_application_mirror",
    }
)


def is_non_serving_command(argv: list[str]) -> bool:
    return len(argv) > 1 and argv[1] in NON_SERVING_COMMANDS


def amqp_consumers_enabled() -> bool:
    return os.environ.get("AMQP_CONSUMERS_ENABLED", "true").strip().lower() not in {"false", "0", "no", "off"}
