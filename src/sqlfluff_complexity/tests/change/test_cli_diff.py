"""Command and public API parity across real snapshots and a local repository."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from sqlfluff_complexity.change import api
from sqlfluff_complexity.change.output import format_diff
from sqlfluff_complexity.cli import main
from sqlfluff_complexity.tests.change.test_git import commit_all, run_git

if TYPE_CHECKING:
    from pathlib import Path


def _capture(root: Path, name: str) -> Path:
    path = root / name
    assert main(["baseline", "--repo", str(root), "--output", str(path)]) == 0
    return path


def _reports(base: Path, head: Path) -> list[str]:
    return ["diff", "--base-report", str(base), "--head-report", str(head)]


GATE = ["--gate", "progressive", "--max-score", "60"]


def test_progressive_cli(tmp_path: Path) -> None:
    for name in ("a.sql", "b.sql", "old.sql"):
        (tmp_path / name).write_text("SELECT 1")
    base = _capture(tmp_path, "base.json")
    (tmp_path / "old.sql").rename(tmp_path / "new.sql")
    head = _capture(tmp_path, "head.json")

    def scores(path: Path, values: tuple[int, ...]) -> None:
        snapshot = api.load_snapshot(path)
        files = {
            p: replace(entry, score=value) for (p, entry), value in zip(snapshot.entries.items(), values, strict=True)
        }
        path.write_text(api.serialize_snapshot(replace(snapshot, entries=files)))

    scores(base, (85, 20, 5))
    scores(head, (72, 20, 45))
    output = tmp_path / "result.json"
    args = [*_reports(base, head), *GATE, "--format", "json", "--output", str(output)]
    assert main(args) == 0
    comparison = api.compare_reports(base, head)
    gate = api.evaluate_gate(comparison, api.GatePolicy("progressive", 60))
    expected = format_diff(comparison, gate, "json")
    assert output.read_text() == expected
    assert main(args) == 0
    assert output.read_text() == expected
    scores(head, (86, 0, 45))
    assert main(args) == 1
    assert json.loads(output.read_text())["gate"]["status"] == "fail"
    (tmp_path / "b.sql").write_text("SELECT FROM")
    assert main(["baseline", "--repo", str(tmp_path), "--output", str(head)]) == 2
    assert main(args) == 2
    assert json.loads(output.read_text())["gate"]["status"] == "indeterminate"


def test_legacy_and_partial(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sql = tmp_path / "q.sql"
    sql.write_text("SELECT 1")
    report = tmp_path / "legacy.json"
    assert main(["report", str(sql), "--format", "json", "--output", str(report)]) == 0
    args = [*_reports(report, report), "--base-root", str(tmp_path), "--head-root", str(tmp_path)]
    assert main(args) == 0
    assert "incomplete_inventory" in capsys.readouterr().out
    assert main([*args, *GATE]) == 2
    snapshot = _capture(tmp_path, "partial.json")
    snapshot.write_text(api.serialize_snapshot(replace(api.load_snapshot(snapshot), completeness="partial")))
    assert main([*_reports(snapshot, snapshot), *GATE]) == 2


@pytest.mark.parametrize(
    "flags",
    [
        [],
        ["--base-report", "b"],
        ["--head-ref", "HEAD"],
        ["--max-score", "2"],
        ["--gate", "delta", "--max-score", "0"],
        [*GATE, "--max-delta", "1"],
        ["--base-ref", "A", "--head-ref", "B", "--base-report", "b", "--head-report", "h"],
    ],
)
def test_invalid(flags: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["diff", *flags]) == 2
    assert "sqlfluff-complexity:" in capsys.readouterr().err


def test_invalid_files(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    assert main(_reports(bad, bad)) == 2
    report = _capture(tmp_path, "valid.json")
    assert main([*_reports(report, report), "--output", str(tmp_path)]) == 2


def test_local_git(tmp_path: Path) -> None:
    run_git(tmp_path, "init")
    old = tmp_path / "old.sql"
    sql = "SELECT a.value, b.name\nFROM accounts a\nJOIN customers b\nON a.id = b.id\n"
    old.write_text(sql)
    commit_all(tmp_path)
    old.rename(tmp_path / "new.sql").write_text(sql.replace("a.id", "a.key_id"))
    commit_all(tmp_path)
    args = ["diff", "--repo", str(tmp_path), "--base-ref", "HEAD~1", "--head-ref", "HEAD"]
    target = tmp_path / "diff.json"
    assert main([*args, "--format", "json", "--output", str(target), *GATE]) == 0
    comparison = json.loads(target.read_text())["comparison"]
    assert comparison["files"][0]["status"] == "renamed"
    assert comparison["files"][0]["delta"] == 0
    assert comparison["structural_events"][0]["kind"] == "join_predicate_changed"
    assert "accounts" not in target.read_text()


def test_unknown_dialect(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "q.sql").write_text("SELECT 1")
    assert main(["baseline", "--repo", str(tmp_path), "--dialect", "nonsense"]) == 2
    assert "Unknown dialect" in capsys.readouterr().err


def test_policy_change(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "q.sql").write_text("SELECT 1")
    base = _capture(tmp_path, "base.json")
    (tmp_path / ".sqlfluff").write_text("[sqlfluff:rules:CPX_C201]\nmax_complexity_score = 1\n")
    head = _capture(tmp_path, "head.json")
    assert main([*_reports(base, head), *GATE]) == 2
    assert "changed_policy" in capsys.readouterr().out
    assert api.compare_reports(base, head).files[0].delta is None
