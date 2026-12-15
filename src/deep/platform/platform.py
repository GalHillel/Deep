"""
deep.platform.platform
~~~~~~~~~~~~~~~~~~~~~~
The repositories a Deep daemon serves next to its own: ``<root>/repos/<name>``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

from deep.core.constants import DEEP_DIR
from deep.core.repository import init_repo
from deep.utils.system import safe_rmtree


class PlatformManager:
    """Manages the repositories below a server root."""

    def __init__(self, server_root: Path):
        self.server_root = server_root
        self.repos_dir = server_root / "repos"

    def get_repo_path(self, name: Optional[str]) -> Path:
        """Where repository *name* is or would be.

        Raises:
            ValueError: If *name* is not a plain directory name.
        """
        if not name or not re.fullmatch(r"[\w][\w.-]*", name) or name.endswith("."):
            raise ValueError(f"invalid repository name '{name or ''}': use letters, digits, '-', '_' and '.'")
        return self.repos_dir / name

    def create_repo(self, name: str) -> Path:
        path = self.get_repo_path(name)
        if path.exists():
            raise ValueError(f"Repository '{name}' already exists.")
        init_repo(path)
        return path

    def delete_repo(self, name: str) -> None:
        path = self.get_repo_path(name)
        if not (path / DEEP_DIR).is_dir():
            raise ValueError(f"Repository '{name}' does not exist.")
        safe_rmtree(path)

    def list_repos(self) -> List[str]:
        return sorted(path.parent.name for path in self.repos_dir.glob(f"*/{DEEP_DIR}") if path.is_dir())
