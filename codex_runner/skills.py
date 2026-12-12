import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .store import Missing


class Skills:
    def __init__(self, root: Path):
        self.root = root

    def directory(self, project_id):
        return self.root / (project_id or "shared")

    def list(self, project_id):
        return sorted(path.parent.name for path in self.directory(project_id).glob("*/SKILL.md"))

    def read(self, project_id, name):
        path = self.directory(project_id) / name / "SKILL.md"
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError as error:
            raise Missing from error

    def put(self, project_id, name, markdown):
        directory = self.directory(project_id) / name
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = directory / "SKILL.md"
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as handle:
            temporary = Path(handle.name)
            try:
                handle.write(markdown)
                handle.flush()
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)

    def delete(self, project_id, name):
        try:
            (self.directory(project_id) / name / "SKILL.md").unlink()
        except FileNotFoundError as error:
            raise Missing from error

    def resolve(self, project_id, names):
        documents = []
        for name in dict.fromkeys(names):
            try:
                markdown = self.read(project_id, name)
            except Missing:
                try:
                    markdown = self.read(None, name)
                except Missing as error:
                    raise ValueError(f"Skill unavailable: {name}") from error
            documents.append(f"Selected skill ({name})\n{markdown}")
        return documents
