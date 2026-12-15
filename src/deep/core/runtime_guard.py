"""
deep.core.runtime_guard
~~~~~~~~~~~~~~~~~~~~~~~

Stops the ``deep`` command from starting a local ``git`` program.

Deep implements Git's formats and protocol itself. This guard turns an
accidental dependency on an installed Git into an error instead of a hidden
requirement. It uses Python's audit hooks, so it sees every way of starting a
process. Only the command line activates it: importing ``deep`` as a library
does not affect the host program.
"""

from __future__ import annotations

import re
import sys
from typing import Any

_PROCESS_EVENTS = {"subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn"}
_hooked = False
_active = False


def _program(word: str) -> str:
    """``C:\\Git\\git.exe`` -> ``git``"""
    name = re.split(r"[\\/]", word.strip("\"'"))[-1].lower()
    return name[:-4] if name.endswith(".exe") else name


def _contains_forbidden(cmd: Any) -> bool:
    """Whether a command (argument list or shell string) runs ``git``."""
    if isinstance(cmd, bytes):
        cmd = cmd.decode("utf-8", "replace")
    if isinstance(cmd, (list, tuple)):
        return bool(cmd) and _program(str(cmd[0])) == "git"
    if not isinstance(cmd, str):
        return False
    # Each command of a shell line: "cd x && git push" runs git, "echo git" does not.
    for part in re.split(r"&&|\|\||[;|&\n]", cmd):
        first = re.match(r"""\s*("[^"]*"|'[^']*'|\S+)""", part)
        if first and _program(first.group(1)) == "git":
            return True
    return False


def _hook(event: str, args: tuple) -> None:
    if _active and event in _PROCESS_EVENTS:
        for value in args[:3]:
            if _contains_forbidden(value):
                raise RuntimeError(f"Deep runtime GUARD: refused to run {value!r}. "
                                   "Deep does not use external version control tools.")


def activate() -> None:
    """Turn the guard on for this process."""
    global _hooked, _active
    if not _hooked:
        sys.addaudithook(_hook)  # hooks cannot be removed, so it is added once
        _hooked = True
    _active = True


def deactivate() -> None:
    """Turn the guard off."""
    global _active
    _active = False
