"""The public documentation describes this version."""
import contextlib
import io
import re
import shlex
from pathlib import Path

from deep import __version__
from deep.cli.main import build_parser

ROOT = Path(__file__).parents[2]
PAGES = [ROOT / "README.md", ROOT / "SECURITY.md", *sorted((ROOT / "docs").glob("*.md"))]


def test_addresses_name_this_version():
    for page in (ROOT / "README.md", ROOT / "docs" / "INSTALL.md"):
        found = set(re.findall(r"deep_vcs-([\d.]+)-py3|/download/v([\d.]+)/", page.read_text(encoding="utf-8")))
        assert {a or b for a, b in found} == {__version__}, page.name
    assert f"## [{__version__}]" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def test_commands_in_the_documentation_exist():
    parser = build_parser()
    checked, wrong = 0, []
    for page in PAGES:
        for block in re.findall(r"```console\n(.*?)```", page.read_text(encoding="utf-8"), re.S):
            for line in block.splitlines():
                for command in re.split(r" && | \| ", line.split("  #")[0]):
                    words = shlex.split(command.strip().lstrip("$ "), comments=True)
                    if not words or words[0] != "deep" or "..." in words:
                        continue
                    checked += 1
                    try:
                        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                            parser.parse_args(words[1:])
                    except SystemExit as stopped:
                        if stopped.code:
                            wrong.append(f"{page.name}: {command.strip()}")
    assert checked > 60 and not wrong, wrong


def test_version_option(capsys):
    try:
        build_parser().parse_args(["--version"])
    except SystemExit as stopped:
        assert stopped.code == 0
    assert capsys.readouterr().out.strip() == f"Deep version {__version__}"
