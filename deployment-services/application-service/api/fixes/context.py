from dataclasses import dataclass

from api.builds.preflight_result import Preflight
from api.fixes.model import FixFile, SourceTree


@dataclass(frozen=True)
class FixContext:
    """What a generator sees: the tree under the build context and what the source preflight says of it."""
    tree: SourceTree
    preflight: Preflight

    @property
    def files(self) -> set[str]:
        return self.tree.root_files

    @property
    def builds_from_dockerfile(self) -> bool:
        return "Dockerfile" in self.tree.root_files

    def read(self, name: str) -> str | None:
        return self.tree.read(name) if name in self.tree.paths else None

    def replace(self, path: str, content: str, mode: str) -> FixFile:
        return FixFile(path, mode, content, self.read(path), self.tree.modes.get(path))
