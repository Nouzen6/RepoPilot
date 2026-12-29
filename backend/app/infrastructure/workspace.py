"""RepoPilot workspace paths, independent of the database settings."""

import os
import stat
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[3] / "workspace"


class WorkspaceError(Exception):
    pass


def check_path(path: Path) -> None:
    """Reject links, including dangling links and Windows junctions."""
    if not path.is_absolute() or ".." in path.parts:
        raise WorkspaceError("Expected an absolute path without parent traversal.")

    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            raise WorkspaceError("Cannot inspect workspace path.") from exc

        attributes = getattr(info, "st_file_attributes", 0)
        if stat.S_ISLNK(info.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise WorkspaceError("Linked workspace paths are not allowed.")


def get_workspace_root() -> Path:
    """REPOPILOT_WORKSPACE_ROOT must be an absolute local path."""
    root = Path(os.environ.get("REPOPILOT_WORKSPACE_ROOT", DEFAULT_ROOT))
    if root.drive.startswith("\\\\"):
        raise WorkspaceError("Use a local workspace directory.")
    check_path(root)
    return root


def get_repository_path(project_id: int) -> Path:
    if type(project_id) is not int or project_id <= 0:
        raise WorkspaceError("Project ID must be a positive integer.")
    path = get_workspace_root() / "repositories" / str(project_id)
    check_path(path)
    return path


def ensure_workspace() -> Path:
    """Create the shared parent directories only."""
    root = get_workspace_root()
    repositories = root / "repositories"
    check_path(repositories)
    try:
        repositories.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise WorkspaceError("Cannot create workspace directories.") from exc
    check_path(repositories)
    return root
