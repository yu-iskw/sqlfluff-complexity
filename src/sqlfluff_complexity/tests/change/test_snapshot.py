"""Capture and load complete and legacy report artifacts."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest
import sqlfluff

from sqlfluff_complexity.change.snapshot import capture_snapshot, load_snapshot, serialize_snapshot
from sqlfluff_complexity.report import analyze_paths, format_json_report

if TYPE_CHECKING:
    from pathlib import Path


def test_snapshot_round_trip(tmp_path: Path) -> None:
    (tmp_path / "ok.sql").write_text("SELECT 1")
    (tmp_path / "bad.sql").write_text("SELECT FROM")
    snapshot = capture_snapshot(tmp_path, dialect="ansi")
    assert snapshot.entries["ok.sql"].score == 0
    bad = snapshot.entries["bad.sql"]
    assert bad.score is bad.metrics is None
    assert bad.errors
    target = tmp_path / "report.json"
    for source in (snapshot, replace(snapshot, completeness="partial")):
        payload = serialize_snapshot(source)
        assert "SELECT" not in payload
        assert str(tmp_path) not in payload
        target.write_text(payload)
        assert load_snapshot(target) == source
        assert payload == serialize_snapshot(load_snapshot(target))


def test_legacy(tmp_path: Path) -> None:
    path = tmp_path / "query.sql"
    path.write_text("SELECT 1")
    report = analyze_paths([path, tmp_path / "missing.sql"], dialect="ansi")
    target = tmp_path / "report.json"
    target.write_text(format_json_report(report))
    with pytest.raises(ValueError, match="explicit"):
        load_snapshot(target)
    snapshot = load_snapshot(target, root=tmp_path)
    assert snapshot.context_digest is None
    assert snapshot.completeness == "partial"
    assert report.entries[0].metrics is not None
    assert snapshot.entries["query.sql"].metrics == report.entries[0].metrics.to_report_counters()
    assert snapshot.entries["missing.sql"].errors
    assert snapshot.entries["missing.sql"].score is None


def test_provenance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("before", "after"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "m.sql").write_text("SELECT * FROM a JOIN b ON a.id=b.id")
    before = capture_snapshot(tmp_path / "before", dialect="ansi")
    assert before == capture_snapshot(tmp_path / "after", dialect="ansi")
    config = tmp_path / "after" / ".sqlfluff"
    common = "[sqlfluff:rules:CPX_C201]\npath_overrides = m.sql:max_joins=0\n"
    config.write_text(common)
    after = capture_snapshot(tmp_path / "after", dialect="ansi")
    entry = after.entries["m.sql"]
    assert entry.policy_digest != before.entries["m.sql"].policy_digest
    assert entry.findings[0].actual == 1
    config.write_text(common + 'complexity_weights = {"joins": 9}\n')
    weighted = capture_snapshot(tmp_path / "after", dialect="ansi")
    assert weighted.entries["m.sql"].policy_digest != entry.policy_digest
    assert weighted.entries["m.sql"].score == 9
    monkeypatch.setattr(sqlfluff, "__version__", "different")
    assert weighted.context_digest != capture_snapshot(tmp_path / "after", dialect="ansi").context_digest


def test_templating(tmp_path: Path) -> None:
    (tmp_path / "a.sql").write_text("SELECT {{ 2 }}")
    with pytest.raises(ValueError, match="trusted"):
        capture_snapshot(tmp_path, dialect="ansi")
    snapshot = capture_snapshot(tmp_path, dialect="ansi", trusted_templating=True)
    assert snapshot.entries["a.sql"].policy_digest is None
    (tmp_path / ".sqlfluff").write_text("[sqlfluff]\ntemplater = dbt\n")
    with pytest.raises(ValueError, match="Unsupported"):
        capture_snapshot(tmp_path, dialect="ansi", trusted_templating=True)


@pytest.mark.parametrize(
    "payload", ["{", "[]", '{"version":"1","findings":[]}', '{"schema_version":1,"schema_version":2}']
)
def test_invalid_report(tmp_path: Path, payload: str) -> None:
    target = tmp_path / "report.json"
    target.write_text(payload)
    with pytest.raises(ValueError, match=r"Expected|Expecting|Missing|Duplicate|Unsafe"):
        load_snapshot(target)


@pytest.mark.parametrize(
    ("key", "value"), [("path", "../file.sql"), ("path", "./ok.sql"), ("score", False), ("metrics", {"joins": True})]
)
def test_invalid_entries(tmp_path: Path, key: str, value: object) -> None:
    (tmp_path / "ok.sql").write_text("SELECT 1")
    (tmp_path / "a.sql").write_text("SELECT 2")
    data = json.loads(serialize_snapshot(capture_snapshot(tmp_path, dialect="ansi")))
    data["entries"][0][key] = value
    target = tmp_path / "report.json"
    target.write_text(json.dumps(data))
    with pytest.raises(ValueError, match=r"Expected|Expecting|Missing|Duplicate|Unsafe"):
        load_snapshot(target)
