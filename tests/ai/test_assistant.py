"""Suggestions from fixed rules."""

import pytest

from deep.ai.assistant import Assistant
from deep.cli.main import main
from deep.core.errors import DeepCLIException


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    main(["init"])
    stage(tmp_path, "src/calc/math.py", "def add(a, b):\n    return a + b\n")
    main(["commit", "-m", "base"])
    return tmp_path


def stage(repo, path, text):
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text, encoding="utf-8")
    main(["add", path])


def test_message_describes_the_staged_changes(repo):
    assert Assistant(repo).commit_message() is None
    stage(repo, "src/calc/math.py", "def add(a, b):\n    return a + b\n\ndef sub(a, b):\n    return a - b\n")
    assert Assistant(repo).commit_message().text == "feat(calc): add sub"


@pytest.mark.parametrize("path, text, expected", [
    ("README.md", "# x\n", "docs: add README.md"),
    ("tests/test_math.py", "def test(): pass\n", "test: add test_math.py"),
    ("pyproject.toml", "[project]\n", "build: add pyproject.toml"),
    ("src/calc/math.py", "def add(a, b):\n    # fixes the overflow bug\n    return int(a) + b\n",
     "fix(calc): update math.py"),
    ("src/calc/math.py", "def add(x, y):\n    return x + y\n", "refactor(calc): update math.py"),
])
def test_types(repo, path, text, expected):
    stage(repo, path, text)
    assert Assistant(repo).commit_message().text == expected


def test_removed_public_name_is_pointed_out(repo):
    stage(repo, "src/calc/math.py", "def plus(a, b):\n    return a + b\n")
    assert "no longer has add" in Assistant(repo).commit_message().details[0]


def test_review(repo):
    stage(repo, "a.py", 'import os\npassword = "correct-horse-battery"\nbreakpoint()\n')
    stage(repo, "b.py", "def broken(:\n")
    details = Assistant(repo).review().details
    assert details == ["a.py:2: looks like a secret", "a.py:3: debugging statement", "b.py: Python syntax error"]


def test_branch_name(repo, capsys):
    main(["ai", "branch-name", "--description", "Fix the login_page crash!"])
    assert capsys.readouterr().out.strip() == "fix/fix-the-login-page-crash"


def test_predict_merge_agrees_with_the_merge(repo, capsys):
    main(["checkout", "-b", "topic"])
    stage(repo, "src/calc/math.py", "def add(a, b):\n    return b + a\n")
    main(["commit", "-m", "topic"])
    main(["checkout", "main"])
    main(["ai", "predict-merge", "--source", "topic"])
    assert "without conflicts" in capsys.readouterr().out
    stage(repo, "src/calc/math.py", "def add(a, b):\n    return a - b\n")
    main(["commit", "-m", "main"])
    main(["ai", "predict-merge", "--source", "topic"])
    assert "src/calc/math.py (content)" in capsys.readouterr().out
    with pytest.raises(DeepCLIException):
        main(["merge", "topic"])


def test_commit_with_suggestion(repo, monkeypatch, capsys):
    stage(repo, "README.md", "# x\n")
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    main(["commit", "--ai"])
    main(["log", "-n", "1"])
    assert "docs: add README.md" in capsys.readouterr().out
