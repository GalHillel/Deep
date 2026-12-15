"""
deep.core.locks
~~~~~~~~~~~~~~~

Lock files that work between threads and processes on every platform.

A lock is a file created with ``O_CREAT | O_EXCL``, which is atomic. It holds
the owner's PID; when that process is gone, the next one to ask for the lock
repairs what the owner left behind and takes over. A lock of a running
process is never broken, however old it is.

Commands that need several locks take them in this order, which rules out
deadlocks: repository (100), branch (200), index (300), packs (400).
"""

from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
from pathlib import Path
from typing import Dict, Optional

#: A lock file without readable content is a crash artifact after this time.
STALE_LOCK_THRESHOLD_SECONDS = 300
_UNREADABLE_LOCK_SECONDS = 10

_O_BINARY = getattr(os, "O_BINARY", 0)


def _is_process_alive(pid: int, since: Optional[float] = None) -> bool:
    """Whether a process runs.

    ``since`` is the time it was last known to run: on Windows, where PIDs
    are reused quickly, a process started later than that is a different one.
    """
    if not isinstance(pid, int) or pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
        except PermissionError:
            return True  # it runs, as another user
        except OSError:
            return False
        return True

    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    query_limited_information, still_active, access_denied = 0x1000, 259, 5
    handle = kernel32.OpenProcess(query_limited_information, False, pid)
    if not handle:
        return ctypes.get_last_error() == access_denied
    handle = wintypes.HANDLE(handle)
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != still_active:
            return False
        if since is not None:
            times = [wintypes.FILETIME() for _ in range(4)]
            if kernel32.GetProcessTimes(handle, *map(ctypes.byref, times)):
                ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
                started = ticks / 1e7 - 11644473600
                if started > since + 2:
                    return False
        return True
    finally:
        kernel32.CloseHandle(handle)


class BaseLock:
    """A re-entrant lock backed by a lock file."""

    level: int = 0
    _thread_local = threading.local()
    _lock_registry: Dict[str, threading.RLock] = {}
    _registry_lock = threading.Lock()

    def __init__(self, lock_path: Path, timeout: float = 60.0):
        self.lock_path = Path(lock_path)
        self.timeout = timeout
        self.pid = os.getpid()
        self.lock_id = os.path.normcase(os.path.abspath(self.lock_path))
        with self._registry_lock:
            self._process_lock = self._lock_registry.setdefault(self.lock_id, threading.RLock())

    def _get_counter(self) -> Dict[str, int]:
        """How often this thread holds each lock."""
        if not hasattr(self._thread_local, "counters"):
            self._thread_local.counters = {}
        return self._thread_local.counters

    def _get_lock_meta(self) -> Optional[dict]:
        """Owner data from the lock file, or ``None`` if unreadable."""
        try:
            data = self.lock_path.read_bytes().decode("utf-8").strip()
            meta = json.loads(data)
        except (OSError, ValueError):
            return None
        if isinstance(meta, int):  # early releases stored the bare PID
            return {"pid": meta}
        return meta if isinstance(meta, dict) else None

    def _get_lock_pid(self) -> Optional[int]:
        meta = self._get_lock_meta()
        return meta.get("pid") if meta else None

    def _is_stale(self, meta: Optional[dict]) -> bool:
        """Whether the owner of the existing lock file is gone.

        Called while this process holds the in-process lock, so a file with
        our own PID is left over from an earlier process with the same PID.
        """
        if meta is None or not isinstance(meta.get("pid"), int):
            try:
                age = time.time() - self.lock_path.stat().st_mtime
            except OSError:
                return False
            return age > _UNREADABLE_LOCK_SECONDS
        if meta["pid"] == os.getpid():
            return True
        return not _is_process_alive(meta["pid"], since=meta.get("timestamp"))

    def _try_create(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_BINARY)
        except FileExistsError:
            return False
        except PermissionError:
            # Windows reports this while a just deleted lock still exists.
            if sys.platform == "win32" and os.access(self.lock_path.parent, os.W_OK):
                return False
            raise
        try:
            os.write(fd, json.dumps({"pid": os.getpid(), "timestamp": time.time(),
                                     "thread": threading.get_ident()}).encode())
        finally:
            os.close(fd)
        return True

    def _break_stale(self, meta: Optional[dict]) -> None:
        """Remove a dead owner's lock file.

        Two waiting processes may notice it at once. A guard file makes sure
        the slower one cannot delete the lock the faster one just created.
        """
        guard = self.lock_path.with_name(self.lock_path.name + ".break")
        try:
            fd = os.open(guard, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except OSError:
            try:
                if time.time() - guard.stat().st_mtime > _UNREADABLE_LOCK_SECONDS:
                    guard.unlink()
            except OSError:
                pass
            return
        os.close(fd)
        try:
            if self._get_lock_meta() == meta:
                self._pre_acquire_recovery(meta.get("pid") if meta else None)
                self.lock_path.unlink()
        except FileNotFoundError:
            pass
        except PermissionError:
            pass
        finally:
            try:
                guard.unlink()
            except OSError:
                pass

    def acquire(self) -> None:
        """Take the lock, waiting up to ``timeout`` seconds.

        Raises:
            TimeoutError: A running process still holds it.
        """
        counters = self._get_counter()
        if counters.get(self.lock_id, 0) > 0:
            self._process_lock.acquire()
            counters[self.lock_id] += 1
            return

        deadline = time.monotonic() + self.timeout
        if not self._process_lock.acquire(timeout=self.timeout):
            raise TimeoutError(f"Timed out waiting for {self.lock_path} (held by another thread)")
        try:
            delay = 0.005
            while not self._try_create():
                meta = self._get_lock_meta()
                if self.lock_path.exists() and self._is_stale(meta):
                    self._break_stale(meta)
                    continue
                if time.monotonic() > deadline:
                    owner = f"process {meta.get('pid')}" if meta else "another process"
                    raise TimeoutError(f"Timed out waiting for {self.lock_path} (held by {owner}). "
                                       "If no Deep process is running, delete that file.")
                time.sleep(delay * (0.5 + random.random()))
                delay = min(delay * 1.6, 0.1)
        except BaseException:
            self._process_lock.release()
            raise
        counters[self.lock_id] = 1

    def _pre_acquire_recovery(self, stale_pid: Optional[int]) -> None:
        """Repair what a dead owner left behind (overridden by subclasses)."""

    def release(self) -> None:
        """Give the lock back; does nothing if this thread does not hold it."""
        counters = self._get_counter()
        held = counters.get(self.lock_id, 0)
        if held <= 0:
            return
        try:
            if held > 1:
                counters[self.lock_id] = held - 1
                return
            del counters[self.lock_id]
            for attempt in range(20):
                try:
                    self.lock_path.unlink()
                    break
                except FileNotFoundError:
                    break
                except OSError:  # another process is reading it
                    time.sleep(0.005 * (attempt + 1))
        finally:
            self._process_lock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()


class RepositoryLock(BaseLock):
    """Serialises commands that change the repository."""

    level = 100

    def __init__(self, dg_dir: Path, timeout: float = 30.0):
        super().__init__(dg_dir / "repo.lock", timeout)
        self.dg_dir = dg_dir

    def _pre_acquire_recovery(self, stale_pid: Optional[int]) -> None:
        from deep.storage.recovery import recover_stale_index_backups
        recover_stale_index_backups(self.dg_dir)


class BranchLock(BaseLock):
    """Protects one branch; the same file that ``refs`` locks."""

    level = 200

    def __init__(self, dg_dir: Path, branch_name: str, timeout: float = 10.0):
        super().__init__(dg_dir / "refs" / "heads" / f"{branch_name}.lock", timeout)


class IndexLock(BaseLock):
    """Protects the staging area."""

    level = 300

    def __init__(self, dg_dir: Path, timeout: float = 10.0):
        super().__init__(dg_dir / "index.lock", timeout)
        self.dg_dir = dg_dir

    def _pre_acquire_recovery(self, stale_pid: Optional[int]) -> None:
        from deep.storage.recovery import recover_stale_index_backups
        recover_stale_index_backups(self.dg_dir)


class PackfileLock(BaseLock):
    """Serialises writing and deleting packs."""

    level = 400

    def __init__(self, dg_dir: Path, timeout: float = 60.0):
        super().__init__(dg_dir / "objects" / "pack" / "packing.lock", timeout)
