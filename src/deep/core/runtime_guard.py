"""
deep.core.runtime_guard
~~~~~~~~~~~~~~~~~~~~~~~

Stops the ``deep`` command from starting another version control program.

Deep implements Git's formats and protocol itself. This guard turns an
accidental dependency on an installed Git into an error instead of a hidden
requirement. It uses Python's audit hooks, so it sees every way of starting a
process, and nothing in the program turns it off. Only the command line
activates it: importing ``deep`` as a library does not affect the host program.
"""

from __future__ import annotations

import re
import sys
from typing import Any, Iterable, List

#: For each event that starts a process, the positions of the program and its arguments.
_PROCESS_EVENTS = {
    "subprocess.Popen": (0, 1),
    "os.system": (0,),
    "os.exec": (0, 1),
    "os.spawn": (1, 2),
    "os.posix_spawn": (0, 1),
    "os.startfile": (0,),
}
_PROGRAMS = {"git", "gix", "hg", "svn", "jj", "bzr", "fossil"}
_SHELLS = {"sh", "bash", "dash", "zsh", "ksh", "ash", "fish", "cmd", "powershell", "pwsh"}
_WRAPPERS = {"env", "nohup", "sudo", "nice", "time", "xargs", "command", "exec", "start", "call", "busybox"}
_hooked = False
_active = False


def _program(word: str) -> str:
    """``C:\\Git\\git.exe`` -> ``git``"""
    name = re.split(r"[\\/]", word.strip("\"'"))[-1].lower()
    return re.sub(r"\.(exe|cmd|bat|com)$", "", name)


def _words_run_forbidden(words: List[str]) -> bool:
    if not words:
        return False
    name, rest = _program(words[0]), words[1:]
    if name in _PROGRAMS or name.startswith("git-"):
        return True
    if name in _SHELLS:
        # The command line of a shell: what follows -c, /c, -Command.
        for i, word in enumerate(rest):
            if re.match(r"(/[a-z]*[ck]|-[a-z]*c|-command)$", word, re.IGNORECASE):
                return _line_runs_forbidden(" ".join(rest[i + 1:]))
        return False
    if name in _WRAPPERS:
        while rest and (rest[0].startswith("-") or "=" in rest[0]):
            rest = rest[1:]
        return _words_run_forbidden(rest)
    return False


def _line_runs_forbidden(line: str) -> bool:
    """Each command of a shell line: "cd x && git push" runs git, "echo git" does not."""
    line = line.strip()
    if len(line) > 1 and line[0] == line[-1] == '"' and '"' in line[1:-1]:
        line = line[1:-1]  # cmd.exe /c "..." with quotes inside
    words = re.findall(r"""(?:"[^"]*"|'[^']*'|[^\s"'])+""", line)
    if words and _program(words[0]) in _SHELLS:
        return _words_run_forbidden([words[0]] + [w.strip("\"'") if " " not in w else w[1:-1] for w in words[1:]])
    return any(_words_run_forbidden(re.findall(r"""(?:"[^"]*"|'[^']*'|[^\s"'])+""", part.strip(" \t(){}\"'`$")))
               for part in re.split(r"&&|\|\||[;|&\n`]|\$\(", line))


def _contains_forbidden(cmd: Any) -> bool:
    """Whether a command (argument list or shell string) runs another version control program."""
    if isinstance(cmd, bytes):
        cmd = cmd.decode("utf-8", "replace")
    if isinstance(cmd, str):
        return _line_runs_forbidden(cmd)
    if isinstance(cmd, Iterable):
        return _words_run_forbidden([w.decode("utf-8", "replace") if isinstance(w, bytes) else str(w) for w in cmd])
    return False


def _hook(event: str, args: tuple) -> None:
    if not _active or event not in _PROCESS_EVENTS:
        return
    for position, index in enumerate(_PROCESS_EVENTS[event]):
        value = args[index] if index < len(args) else None
        if value is None:
            continue
        # A program is one path, which may contain spaces. os.system gets a whole line.
        is_program = position == 0 and event != "os.system"
        if _contains_forbidden([value] if is_program else value):
            raise RuntimeError(f"Deep runtime GUARD: refused to run {value!r}. "
                               "Deep does not use external version control tools.")


def activate() -> None:
    """Turn the guard on for this process."""
    global _hooked, _active
    if not _hooked:
        sys.addaudithook(_hook)  # hooks cannot be removed, so it is added once
        _hooked = True
    _active = True
