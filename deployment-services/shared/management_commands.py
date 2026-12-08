NON_SERVING_COMMANDS = frozenset(
    {
        "migrate",
        "makemigrations",
        "collectstatic",
        "check",
        "shell",
        "test",
        "apply_dns_writer_grants",
    }
)


def is_non_serving_command(argv: list[str]) -> bool:
    return len(argv) > 1 and argv[1] in NON_SERVING_COMMANDS
