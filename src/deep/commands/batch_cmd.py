"""
deep.commands.batch_cmd
~~~~~~~~~~~~~~~~~~~~~~~
Deep ``batch`` command: run the commands in a file, one per line.

Each command is a transaction of its own. The first one that fails ends the
batch; what earlier lines did stays.
"""

from __future__ import annotations

import shlex
import sys
from pathlib import Path

from deep.core.errors import DeepCLIException, DeepError
from deep.core.repository import find_repo


def run(args) -> None:
    """Execute the ``batch`` command."""
    from deep.cli.main import main

    try:
        find_repo()
        text = Path(args.script).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    done = 0
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        print(f"> deep {line}", flush=True)
        try:
            parts = shlex.split(line)
            if parts[0] == "batch":
                raise DeepError("a batch cannot run another batch")
            main(parts)
            code = 0
        except (DeepCLIException, SystemExit) as exc:
            code = exc.code if isinstance(exc.code, int) else 0 if exc.code is None else 1
        except (ValueError, DeepError) as exc:
            print(f"Deep: error: {exc}", file=sys.stderr)
            code = 1
        if code:
            print(f"Deep: batch stopped at line {number} of '{args.script}' after {done} command(s).", file=sys.stderr)
            raise DeepCLIException(code)
        done += 1
    print(f"Deep: batch complete: {done} command(s).")
