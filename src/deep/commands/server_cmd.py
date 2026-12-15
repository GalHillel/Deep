"""
deep.commands.server_cmd
~~~~~~~~~~~~~~~~~~~~~~~~
Deep ``server`` command: the Deep daemon and Studio as one background process.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.repository import find_repo

HOST = "127.0.0.1"


def _fail(message: str) -> DeepCLIException:
    print(f"Deep: error: {message}", file=sys.stderr)
    return DeepCLIException(1)


def _running(state_file: Path) -> Optional[Dict[str, Any]]:
    """The server's recorded state, if that server still answers.

    A process ID alone proves nothing: after a crash the system may have given
    it to another program, which must not be stopped.
    """
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
        with urllib.request.urlopen(f"http://{HOST}:{state['port']}/api/health", timeout=3) as response:
            healthy = json.load(response)["data"]
        return state if healthy["pid"] == state["pid"] else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _start(repo_root: Path, state_file: Path, port: int, daemon_port: int) -> None:
    if _running(state_file):
        raise _fail("the server is already running.")
    state_file.unlink(missing_ok=True)
    flags = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW} \
        if sys.platform == "win32" else {"start_new_session": True}
    process = subprocess.Popen(
        [sys.executable, "-m", "deep", "server", "_serve", "--port", str(port), "--daemon-port", str(daemon_port)],
        cwd=repo_root, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **flags)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and process.poll() is None:
        state = _running(state_file)
        if state:
            print(f"Deep: server started (PID {state['pid']}).")
            print(f"  Studio: http://{HOST}:{port}\n  Daemon: deep://{HOST}:{daemon_port}")
            return
        time.sleep(0.2)
    process.kill()
    raise _fail(f"the server did not start. Are ports {port} and {daemon_port} free?")


def _stop(state_file: Path) -> None:
    state = _running(state_file)
    if state is None:
        state_file.unlink(missing_ok=True)
        raise _fail("the server is not running.")
    os.kill(state["pid"], signal.SIGTERM)
    deadline = time.monotonic() + 10
    while _running(state_file) and time.monotonic() < deadline:
        time.sleep(0.1)
    state_file.unlink(missing_ok=True)
    print("Deep: server stopped.")


def _serve(repo_root: Path, state_file: Path, port: int, daemon_port: int) -> None:
    from deep.network.daemon import DeepDaemon
    from deep.web.dashboard import create_server

    os.chdir(repo_root)
    with create_server(repo_root, HOST, port) as web:
        state_file.write_text(json.dumps({"pid": os.getpid(), "port": web.server_address[1],
                                          "daemon_port": daemon_port}), encoding="utf-8")
        threading.Thread(target=web.serve_forever, daemon=True).start()
        asyncio.run(DeepDaemon(repo_root, host=HOST, port=daemon_port).start())


def run(args) -> None:
    """Execute the ``server`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        raise _fail(str(exc))
    state_file = repo_root / DEEP_DIR / "server.json"
    action, ports = args.server_command, (args.port, args.daemon_port)
    if action == "start":
        _start(repo_root, state_file, *ports)
    elif action == "stop":
        _stop(state_file)
    elif action == "restart":
        if _running(state_file):
            _stop(state_file)
        _start(repo_root, state_file, *ports)
    elif action == "_serve":
        _serve(repo_root, state_file, *ports)
    else:
        state = _running(state_file)
        print(f"Deep: server is running (PID {state['pid']}): Studio on port {state['port']}, daemon on port "
              f"{state['daemon_port']}." if state else "Deep: server is not running.")
