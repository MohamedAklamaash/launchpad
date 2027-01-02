from collections.abc import Callable
from dataclasses import dataclass, field

MODE_FILE = "100644"
MODE_EXEC = "100755"


@dataclass(frozen=True)
class FixFile:
    path: str
    mode: str
    content: str | None
    original: str | None = None
    previous_mode: str | None = None

    @property
    def is_new(self) -> bool:
        return self.original is None and self.previous_mode is None


@dataclass(frozen=True)
class FixProposal:
    id: str
    title: str
    explanation: str
    files: tuple[FixFile, ...]
    addresses: tuple[str, ...] = ()
    resolves_refusal: bool = False

    @property
    def needs_file_mode(self) -> bool:
        return any(f.mode == MODE_EXEC for f in self.files)

    def under(self, prefix: str) -> "FixProposal":
        if not prefix:
            return self
        moved = tuple(FixFile(f"{prefix}/{f.path}", f.mode, f.content, f.original, f.previous_mode) for f in self.files)
        return FixProposal(self.id, self.title, self.explanation, moved, self.addresses, self.resolves_refusal)


@dataclass(frozen=True)
class SourceTree:
    paths: frozenset[str]
    read: Callable[[str], str | None]
    modes: dict[str, str] = field(default_factory=dict)
    head_sha: str = ""
    branch: str = ""

    @property
    def root_files(self) -> set[str]:
        return {p for p in self.paths if "/" not in p}

    def scoped(self, prefix: str) -> "SourceTree":
        if not prefix:
            return self
        head = f"{prefix}/"
        return SourceTree(
            frozenset(p[len(head):] for p in self.paths if p.startswith(head)),
            lambda name: self.read(head + name),
            {p[len(head):]: m for p, m in self.modes.items() if p.startswith(head)},
            self.head_sha, self.branch,
        )
