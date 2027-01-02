import shlex
from dataclasses import dataclass

MAX_COMMAND_LENGTH = 255
INSTALL, BUILD, START = "install_command", "build_command", "start_command"
COMMAND_FIELDS = (INSTALL, BUILD, START)
LABELS = {INSTALL: "Install command", BUILD: "Build command", START: "Start command"}
BUILD_METHOD_KEY = "build_method"
BUILDPACKS_METHOD = "buildpacks"

TOO_LONG = "Keep it under 255 characters. Put long commands in a script in your repository and run that."
MULTILINE = "Use a single line. Put several steps in a script in your repository, for example ./start.sh, and run that."
UNBALANCED = "The quotes do not match. Close every quote, or put the command in a script in your repository and run that."


class CommandError(ValueError):
    pass


def clean_command(field: str, value) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise CommandError(f"{LABELS[field]}: must be text")
    text = value.strip()
    if len(text) > MAX_COMMAND_LENGTH:
        raise CommandError(f"{LABELS[field]}: {TOO_LONG}")
    if any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise CommandError(f"{LABELS[field]}: {MULTILINE}")
    try:
        shlex.split(text)
    except ValueError:
        raise CommandError(f"{LABELS[field]}: {UNBALANCED}") from None
    return text or None


def cleaned_commands(data) -> dict:
    return {field: clean_command(field, data[field]) for field in COMMAND_FIELDS if field in data}


@dataclass(frozen=True)
class BuildCommands:
    install: str | None = None
    build: str | None = None
    start: str | None = None

    @classmethod
    def of(cls, application) -> "BuildCommands":
        return cls(
            (getattr(application, INSTALL, None) or "").strip() or None,
            (getattr(application, BUILD, None) or "").strip() or None,
            (getattr(application, START, None) or "").strip() or None,
        )

    @property
    def any_build_step(self) -> bool:
        return bool(self.install or self.build)


NO_COMMANDS = BuildCommands()


def argv(command: str | None) -> list[str] | None:
    return shlex.split(command or "") or None


def built_with_buildpacks(application) -> bool:
    return (application.metadata or {}).get(BUILD_METHOD_KEY) == BUILDPACKS_METHOD


def runtime_command(application) -> list[str] | None:
    if built_with_buildpacks(application):
        return None
    return argv(application.start_command)


NO_BUILD_STEPS_FOR_DOCKERFILE = (
    "Install command and Build command only apply to builds without a Dockerfile. "
    "Clear them, or set Build with to Buildpacks."
)
NO_BUILD_STEPS_WITHOUT_BUILDPACKS = (
    "Install command and Build command need builds without a Dockerfile, which are not enabled on this Launchpad. "
    "Clear them, or add a Dockerfile that runs those steps."
)


def check_fits_strategy(strategy: str | None, commands: BuildCommands) -> None:
    from shared.buildpacks import STRATEGY_DOCKERFILE, buildpacks_enabled

    if not commands.any_build_step:
        return
    if not buildpacks_enabled():
        raise CommandError(NO_BUILD_STEPS_WITHOUT_BUILDPACKS)
    if strategy == STRATEGY_DOCKERFILE:
        raise CommandError(NO_BUILD_STEPS_FOR_DOCKERFILE)
