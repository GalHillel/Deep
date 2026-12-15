"""
deep.core.worktree
~~~~~~~~~~~~~~~~~~

Moves the working directory from one tree to another without losing work.

Every command that rewrites files (checkout, reset, merge, rebase, stash,
pull, crash recovery) goes through :func:`checkout_tree`. It first decides
what would change, refuses if that would overwrite local edits or untracked
files, and only then touches the disk. Each file is written to a temporary
name and renamed, so a crash leaves every file either old or new.
"""

from __future__ import annotations

import errno
import os
import stat as stat_module
import sys
import tempfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from deep.core.constants import DEEP_DIR
from deep.storage import odb
from deep.storage.index import DeepIndex, DeepIndexEntry, FLAG_SKIP_WORKTREE, make_entry
from deep.storage.objects import Blob, Commit, Tree, TreeEntry, fetch_promised, read_object
from deep.utils.utils import DeepError

#: ``{path: (mode, object ID)}`` for every file of a tree.
FileMap = Dict[str, Tuple[str, str]]

GITLINK = "160000"
SYMLINK = "120000"
EXECUTABLE = "100755"
REGULAR = "100644"

_IS_WINDOWS = sys.platform == "win32"
_WINDOWS_FORBIDDEN = set('<>:"|?*\\')
_WINDOWS_RESERVED = ({"CON", "PRN", "AUX", "NUL"}
                     | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)})
#: Characters HFS+ ignores when comparing names.
_HFS_IGNORED = dict.fromkeys([*range(0x200C, 0x2010), *range(0x202A, 0x202F), *range(0x206A, 0x2070), 0xFEFF])


class WorktreeConflictError(DeepError):
    """The operation would overwrite uncommitted work."""

    def __init__(self, paths: Iterable[str]):
        self.paths = sorted(paths)
        shown = "\n".join(f"  {p}" for p in self.paths[:10])
        more = f"\n  ... and {len(self.paths) - 10} more" if len(self.paths) > 10 else ""
        super().__init__("the following files would be overwritten or deleted by checkout "
                         f"(commit, stash or move them first):\n{shown}{more}")


# ── Trees ────────────────────────────────────────────────────────────

def flatten_tree(objects_dir: Path, tree_sha: str, prefix: str = "") -> FileMap:
    """Every file below a tree, by slash-separated path."""
    files: FileMap = {}
    stack = [(prefix, tree_sha)]
    while stack:
        base, sha = stack.pop()
        tree = read_object(objects_dir, sha)
        if not isinstance(tree, Tree):
            raise DeepError(f"Object {sha} is not a tree")
        for entry in tree.entries:
            path = f"{base}/{entry.name}" if base else entry.name
            if entry.is_tree:
                stack.append((path, entry.sha))
            else:
                files[path] = (entry.mode, entry.sha)
    return files


def commit_files(objects_dir: Path, commit_sha: Optional[str]) -> FileMap:
    """Files of a commit; an empty map for ``None`` (no commits yet)."""
    if not commit_sha:
        return {}
    commit = read_object(objects_dir, commit_sha)
    if not isinstance(commit, Commit):
        raise DeepError(f"{commit_sha} is not a commit")
    return flatten_tree(objects_dir, commit.tree_sha)


def build_tree(objects_dir: Path, files: FileMap) -> str:
    """Write the tree objects for a file map and return the root tree ID."""
    root: dict = {}
    for path, value in files.items():
        node = root
        *parents, name = path.split("/")
        for part in parents:
            node = node.setdefault(part, {})
            if not isinstance(node, dict):
                raise DeepError(f"'{path}': a parent directory is also staged as a file")
        if isinstance(node.get(name), dict):
            raise DeepError(f"'{path}' is staged both as a file and as a directory")
        node[name] = value

    def write(node: dict) -> str:
        entries = [TreeEntry(mode="40000", name=name, sha=write(value)) if isinstance(value, dict)
                   else TreeEntry(mode=value[0], name=name, sha=value[1])
                   for name, value in node.items()]
        return Tree(entries=entries).write(objects_dir)

    return write(root)


def index_files(index: DeepIndex) -> FileMap:
    return {p: (e.mode, e.content_hash) for p, e in index.entries.items()}


# ── Path safety ──────────────────────────────────────────────────────

def path_problem(path: str) -> Optional[str]:
    """Why a repository path cannot be created here, or ``None``."""
    for part in path.split("/"):
        if part in ("", ".", "..") or "\x00" in part:
            return "invalid path component"
        folded = part.translate(_HFS_IGNORED).rstrip(". ").lower().split(":")[0]
        if folded in (DEEP_DIR, ".git", "git~1", "deep~1"):
            return "would write into repository metadata"
        if _IS_WINDOWS:
            if any(c in _WINDOWS_FORBIDDEN or ord(c) < 32 for c in part):
                return "contains a character Windows does not allow"
            if part[-1] in ". ":
                return "ends with a dot or space, which Windows strips"
            if part.split(".")[0].rstrip().upper() in _WINDOWS_RESERVED:
                return "is a reserved Windows device name"
    return None


def check_paths(paths: Iterable[str]) -> None:
    """Reject a set of paths that cannot all exist on this file system."""
    problems = []
    folded: Dict[str, str] = {}
    case_insensitive = sys.platform in ("win32", "darwin")
    for path in paths:
        reason = path_problem(path)
        if reason:
            problems.append(f"  {path!r} {reason}")
        elif case_insensitive:
            other = folded.setdefault(path.casefold(), path)
            if other != path:
                problems.append(f"  {path!r} and {other!r} differ only by case")
    if problems:
        more = f"\n  ... and {len(problems) - 10} more" if len(problems) > 10 else ""
        raise DeepError("cannot check out these paths on this system:\n"
                        + "\n".join(problems[:10]) + more)


# ── Files ────────────────────────────────────────────────────────────

def lstat(path: Path) -> Optional[os.stat_result]:
    try:
        return os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None


def file_mode(st: os.stat_result, recorded: str = REGULAR) -> str:
    """Tree mode of a file. Windows cannot store modes, so keep the recorded one."""
    if stat_module.S_ISLNK(st.st_mode):
        return SYMLINK
    if _IS_WINDOWS:
        return recorded if recorded in (EXECUTABLE, SYMLINK) else REGULAR
    return EXECUTABLE if st.st_mode & 0o100 else REGULAR


def read_file(path: Path, st: Optional[os.stat_result] = None) -> bytes:
    """Content as stored in a blob; for a symlink, its target."""
    st = st or os.lstat(path)
    if stat_module.S_ISLNK(st.st_mode):
        target = os.readlink(path)
        return os.fsencode(target.replace("\\", "/") if _IS_WINDOWS else target)
    with open(path, "rb") as f:
        return f.read()


def file_matches(repo_root: Path, path: str, sha: str, mode: str) -> bool:
    """Whether a file on disk has exactly this content and mode."""
    full = repo_root / path
    st = lstat(full)
    if st is None or stat_module.S_ISDIR(st.st_mode):
        return mode == GITLINK and st is not None
    return file_mode(st, mode) == mode and odb.object_sha("blob", read_file(full, st)) == sha


def entry_matches(repo_root: Path, path: str, entry: DeepIndexEntry, index: DeepIndex) -> bool:
    """Whether a file is unchanged since it was staged (stat data first)."""
    full = repo_root / path
    st = lstat(full)
    if st is None:
        return False
    if (entry.mtime_ns == st.st_mtime_ns and entry.size == st.st_size
            and not index.is_racy(entry) and file_mode(st, entry.mode) == entry.mode):
        return True
    return file_matches(repo_root, path, entry.content_hash, entry.mode)


def _check_parents(repo_root: Path, path: str) -> None:
    """Never write through a symlinked directory: it may lead outside."""
    current = repo_root
    for part in path.split("/")[:-1]:
        current = current / part
        if current.is_symlink():
            raise DeepError(f"'{path}' is beyond a symbolic link ({current.name})")


def write_file(repo_root: Path, path: str, mode: str, data: bytes) -> os.stat_result:
    """Create or replace one file by renaming a finished temporary file.

    The temporary file is inside ``.deep``, so a crash leaves nothing in the
    user's directories. It is next to the target only if that is another volume.
    """
    _check_parents(repo_root, path)
    full = repo_root / path
    full.parent.mkdir(parents=True, exist_ok=True)
    if mode == GITLINK:
        full.mkdir(exist_ok=True)
        return os.lstat(full)
    if full.is_dir() and not full.is_symlink():
        full.rmdir()  # only succeeds on an empty directory
    scratch = repo_root / DEEP_DIR / "tmp"
    try:
        scratch.mkdir(exist_ok=True)
        _place_file(scratch, full, mode, data)
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.ENOENT):
            raise
        _place_file(full.parent, full, mode, data)
    return os.lstat(full)


def _place_file(directory: Path, full: Path, mode: str, data: bytes) -> None:
    """Write a temporary file in ``directory`` and rename it to ``full``."""
    fd, tmp = tempfile.mkstemp(prefix=f".tmp_deep_{os.getpid()}_", dir=str(directory))
    try:
        linked = False
        if mode == SYMLINK:
            os.close(fd)
            os.unlink(tmp)
            try:
                os.symlink(os.fsdecode(data), tmp)
                linked = True
            except OSError:
                # No permission for links (Windows default): like Git, store
                # the link target in a plain file.
                fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o666)
        if not linked:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            if not _IS_WINDOWS:
                umask = os.umask(0)
                os.umask(umask)
                os.chmod(tmp, (0o777 if mode == EXECUTABLE else 0o666) & ~umask)
        _replace(tmp, full)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _replace(tmp: str, full: Path) -> None:
    import time
    for attempt in range(8):
        try:
            os.replace(tmp, full)
            return
        except PermissionError:
            # An editor or virus scanner may hold the file for a moment.
            if attempt == 7:
                raise DeepError(f"cannot replace '{full}': it is open in another program") from None
            time.sleep(0.01 * 2 ** attempt)


def remove_file(repo_root: Path, path: str) -> None:
    """Delete one file and the directories that become empty."""
    full = repo_root / path
    st = lstat(full)
    if st is None:
        return
    _check_parents(repo_root, path)
    try:
        if stat_module.S_ISDIR(st.st_mode):
            full.rmdir()
        else:
            try:
                full.unlink()
            except PermissionError:
                os.chmod(full, stat_module.S_IWRITE)
                full.unlink()
    except OSError as e:
        if stat_module.S_ISDIR(st.st_mode):
            return  # a directory with other content stays
        raise DeepError(f"cannot delete '{path}': {e}") from e
    parent = full.parent
    while parent != repo_root:
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


# ── Switching trees ──────────────────────────────────────────────────

def _blob(objects_dir: Path, path: str, sha: str) -> bytes:
    obj = read_object(objects_dir, sha)
    if not isinstance(obj, Blob):
        raise DeepError(f"'{path}': object {sha} is not a file")
    return obj.data


def _untracked_in_the_way(repo_root: Path, path: str, index: DeepIndex, removed: set) -> List[str]:
    """Untracked files that creating ``path`` would destroy."""
    current = repo_root
    parts = path.split("/")
    for i, part in enumerate(parts[:-1]):
        current = current / part
        st = lstat(current)
        if st is None:
            return []
        if not stat_module.S_ISDIR(st.st_mode):
            blocker = "/".join(parts[:i + 1])
            return [] if blocker in removed else [blocker]
    full = repo_root / path
    st = lstat(full)
    if st is None:
        return []
    if not stat_module.S_ISDIR(st.st_mode):
        return [path]
    blockers = []
    for dirpath, _, names in os.walk(full):
        for name in names:
            rel = (Path(dirpath) / name).relative_to(repo_root).as_posix()
            if rel not in removed:
                blockers.append(rel)
    return blockers


def checkout_tree(repo_root: Path, target: FileMap, index: DeepIndex, *, force: bool = False) -> DeepIndex:
    """Make the tracked files equal to ``target``; return the new index.

    Files whose staged version already equals the target are left alone, so
    unrelated local edits survive. With ``force``, tracked files lose their
    local edits; untracked files in the way are replaced.

    Raises:
        WorktreeConflictError: local work would be lost. Nothing was changed.
    """
    from deep.utils.sparse import load_sparse_patterns, matches_sparse_patterns

    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    patterns = load_sparse_patterns(dg_dir)
    sparse = patterns != ["*"]

    new_index = DeepIndex()
    writes: List[str] = []
    removals = [p for p, e in index.entries.items() if p not in target and not e.skip_worktree]
    removed = set(removals)
    conflicts: List[str] = []

    check_paths(p for p in target if p not in index.entries or force)

    for path, (mode, sha) in target.items():
        entry = index.entries.get(path)
        wanted = not sparse or matches_sparse_patterns(path, patterns)
        same = entry is not None and entry.content_hash == sha and entry.mode == mode and not entry.conflicted
        if not wanted:
            new_index.entries[path] = make_entry(path, sha, mode, extra_flags=FLAG_SKIP_WORKTREE)
            if entry is not None and not entry.skip_worktree:
                removals.append(path)
            continue
        if same and not entry.skip_worktree:
            if not force or entry_matches(repo_root, path, entry, index):
                if entry.mtime_ns and index.is_racy(entry):
                    entry = make_entry(path, sha, mode)
                new_index.entries[path] = entry
                continue
        elif not force:
            full = repo_root / path
            if entry is None or entry.skip_worktree:
                blockers = _untracked_in_the_way(repo_root, path, index, removed)
                if blockers == [path] and file_matches(repo_root, path, sha, mode):
                    new_index.entries[path] = make_entry(path, sha, mode, os.lstat(full))
                    continue
                conflicts.extend(blockers)
            elif lstat(full) is not None and not entry_matches(repo_root, path, entry, index) \
                    and not file_matches(repo_root, path, sha, mode):
                conflicts.append(path)
        writes.append(path)

    if not force:
        for path in removals:
            if lstat(repo_root / path) is not None and not entry_matches(
                    repo_root, path, index.entries[path], index):
                conflicts.append(path)
        if conflicts:
            raise WorktreeConflictError(set(conflicts))

    # Read everything first: a missing object must not leave a half-done switch.
    fetch_promised(objects_dir, [target[path][1] for path in writes if target[path][0] != GITLINK])
    for path in writes:
        mode, sha = target[path]
        if mode != GITLINK and not odb.has_object(objects_dir, sha):
            _blob(objects_dir, path, sha)

    done: List[str] = []
    try:
        for path in removals:
            done.append(path)
            remove_file(repo_root, path)
        for path in writes:
            mode, sha = target[path]
            done.append(path)
            if force:
                _clear_blockers(repo_root, path)
            st = write_file(repo_root, path, mode,
                            b"" if mode == GITLINK else _blob(objects_dir, path, sha))
            new_index.entries[path] = make_entry(path, sha, mode, st)
    except Exception:
        if not force:
            _undo(repo_root, objects_dir, done, index, target)
        raise
    return new_index


def _clear_blockers(repo_root: Path, path: str) -> None:
    """For forced checkouts: remove a file where a directory must be."""
    current = repo_root
    for part in path.split("/")[:-1]:
        current = current / part
        st = lstat(current)
        if st is None:
            return
        if not stat_module.S_ISDIR(st.st_mode):
            current.unlink()
            return


def _undo(repo_root: Path, objects_dir: Path, done: List[str], index: DeepIndex, target: FileMap) -> None:
    """Best effort: put back the files a failed switch already changed."""
    for path in reversed(done):
        entry = index.entries.get(path)
        try:
            if entry is None or entry.skip_worktree:
                if path in target and file_matches(repo_root, path, target[path][1], target[path][0]):
                    remove_file(repo_root, path)
            elif not entry_matches(repo_root, path, entry, index):
                write_file(repo_root, path, entry.mode,
                           b"" if entry.mode == GITLINK else _blob(objects_dir, path, entry.content_hash))
        except (OSError, DeepError, ValueError):
            continue


def finish_interrupted_switch(repo_root: Path, old: FileMap, target: FileMap) -> DeepIndex:
    """Complete a switch that a crash interrupted; return the new index.

    A file is replaced only if it still has its old content. Anything else
    is the user's work: it stays and shows up as modified.
    """
    from deep.utils.sparse import load_sparse_patterns, matches_sparse_patterns

    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    patterns = load_sparse_patterns(dg_dir)
    check_paths(target)
    for path, (mode, sha) in old.items():
        if path not in target and file_matches(repo_root, path, sha, mode):
            remove_file(repo_root, path)

    index = DeepIndex()
    for path, (mode, sha) in target.items():
        if not matches_sparse_patterns(path, patterns):
            index.entries[path] = make_entry(path, sha, mode, extra_flags=FLAG_SKIP_WORKTREE)
            continue
        st = lstat(repo_root / path)
        if st is not None and file_matches(repo_root, path, sha, mode):
            index.entries[path] = make_entry(path, sha, mode, st)
        elif st is None or (path in old and file_matches(repo_root, path, old[path][1], old[path][0])):
            data = b"" if mode == GITLINK else _blob(objects_dir, path, sha)
            index.entries[path] = make_entry(path, sha, mode, write_file(repo_root, path, mode, data))
        else:
            index.entries[path] = make_entry(path, sha, mode)
    return index
