"""The benchmark command measures real commands in a repository of its own."""
import json

from deep.cli.main import main


def test_benchmark_report(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    main(["init"])
    before = sorted((tmp_path / ".deep").rglob("*"))
    main(["benchmark", "--files", "20", "--commits", "2", "--report"])
    assert "Deep" in capsys.readouterr().out
    reports = list(tmp_path.glob("*.json"))
    assert len(reports) == 1
    data = json.loads(reports[0].read_text(encoding="utf-8"))
    assert data
    after = sorted((tmp_path / ".deep").rglob("*"))
    assert [p for p in after if p not in before and "objects" in p.parts] == []
