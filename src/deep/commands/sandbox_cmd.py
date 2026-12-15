"""
deep.commands.sandbox_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~
``deep sandbox``: run a command with a clean environment and a time limit.
This prevents accidents; it does not contain hostile code.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from deep.core.audit import AuditLog
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.repository import find_repo
from deep.core.security import SandboxRunner


def run(args) -> None:
    """Execute the ``sandbox`` command; exits with the command's exit code."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    dg_dir = repo_root / DEEP_DIR

    if args.sandbox_command == "init":
        sandbox_dir = dg_dir / "sandbox"
        print(f"⚓️ Initializing sandbox environment in {sandbox_dir}")
        sandbox_dir.mkdir(parents=True, exist_ok=True)
        (dg_dir / "tmp").mkdir(parents=True, exist_ok=True)
        print("✅ Sandbox initialized.")
        return

    if not args.cmd:
        print("Deep: error: Missing command string for 'run' action.", file=sys.stderr)
        raise DeepCLIException(1)

    timeout = getattr(args, "timeout", None) or SandboxRunner.DEFAULT_TIMEOUT
    runner = SandboxRunner(dg_dir)
    if Path(args.cmd).suffix == ".py" and Path(args.cmd).is_file():
        print(f"🔒 Sandbox: Executing script {args.cmd}")
        result = runner.run(Path(args.cmd).resolve(), timeout=timeout)
    else:
        print(f'🔒 Sandbox: Executing command "{args.cmd}"')
        fd, wrapper = tempfile.mkstemp(suffix=".py", prefix="deep_sandbox_cmd_")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(f"import subprocess, sys\nsys.exit(subprocess.call({args.cmd!r}, shell=True))\n")
        try:
            result = runner.run(Path(wrapper), timeout=timeout)
        finally:
            os.unlink(wrapper)

    if result.stdout:
        print(result.stdout.rstrip())
    if result.stderr:
        print(result.stderr.rstrip(), file=sys.stderr)
    print(f"  Exit code:  {result.exit_code}")
    print(f"  Duration:   {result.duration:.3f}s")
    AuditLog(dg_dir).record(user="sandbox", action="sandbox_exec",
                            details=f"cmd={args.cmd} exit={result.exit_code} duration={result.duration:.3f}s")
    if result.exit_code == 0:
        print("  Sandbox: ✅")
        return
    print("  Sandbox: ❌" + (" timed out" if result.timed_out else ""))
    raise DeepCLIException(result.exit_code if result.exit_code > 0 else 1)
