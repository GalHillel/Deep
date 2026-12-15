"""
deep.commands.benchmark_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~~~
Deep ``benchmark`` command.
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys
from pathlib import Path

from deep._version import __version__
from deep.core.benchmark import run_benchmark
from deep.core.errors import DeepCLIException


def run(args) -> None:
    """Execute the ``benchmark`` command."""
    print(f"Deep {__version__}, Python {platform.python_version()}, {platform.platform()}")
    print(f"Timing a temporary repository with {args.files} files and {args.commits} further commits...\n", flush=True)
    try:
        results = run_benchmark(args.files, args.commits, args.compare_git)
    except subprocess.CalledProcessError as exc:
        print(f"Deep: error: {exc}\n{exc.stderr.decode('utf-8', 'replace')}", file=sys.stderr)
        raise DeepCLIException(1)
    except OSError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    print(f"{'':<38}" + "".join(f"{tool:>10}" for tool in results))
    for step in results["deep"]:
        print(f"{step:<38}" + "".join(f"{times[step]:>9.2f}s" for times in results.values()))
    if args.report:
        Path("benchmark_report.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
        print("\nSaved benchmark_report.json")
