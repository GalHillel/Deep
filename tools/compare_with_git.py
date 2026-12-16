"""Times the same commands with Deep and with an installed Git.

For development only. It is not part of the package: Deep itself never runs Git.

    python tools/compare_with_git.py [files] [commits]
"""
import os
import sys
import tempfile
from pathlib import Path

from deep.core.benchmark import measure

if __name__ == "__main__":
    files, commits = (int(arg) for arg in (sys.argv[1:] + ["1000", "20"][len(sys.argv) - 1:])[:2])
    os.environ.update({f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER")
                       for what, value in (("NAME", "Bench"), ("EMAIL", "bench@localhost"))})
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        deep = measure([sys.executable, "-m", "deep"], Path(directory) / "deep", files, commits)
        git = measure(["git"], Path(directory) / "git", files, commits)
    print(f"{'':<38}{'deep':>10}{'git':>10}")
    for step, seconds in deep.items():
        print(f"{step:<38}{seconds:>9.2f}s{git[step]:>9.2f}s")
