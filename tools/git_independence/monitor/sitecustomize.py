"""Loaded by every Python process of the check: records processes, modules and libraries.

``DEEP_MONITOR`` names the file. One line per event: kind, tab, value.
"""
import os
import sys

_path = os.environ.get("DEEP_MONITOR")
_processes = {"subprocess.Popen", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.startfile"}
_busy = False


def _record(kind, value):
    global _busy
    _busy = True
    try:
        with open(_path, "a", encoding="utf-8") as f:
            f.write(f"{kind}\t{value!r}\n")
    finally:
        _busy = False


def _hook(event, args):
    if _busy:
        return
    if event in _processes:
        _record("process", args[:2] if event != "os.spawn" else args[1:3])
    elif event == "import":
        _record("module", args[0])
    elif event == "ctypes.dlopen":
        _record("library", args[0])


if _path:
    sys.addaudithook(_hook)
