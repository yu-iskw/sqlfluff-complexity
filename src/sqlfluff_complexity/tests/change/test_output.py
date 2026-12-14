"""Golden diff rendering and SARIF head evidence."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from sqlfluff_complexity.change.contracts import (
    ChangeEvent,
    Comparability,
    ComparisonResult,
    Coverage,
    FileDelta,
    FindingChange,
    FindingIdentity,
    GateDecision,
    GateResult,
    GateStatus,
)
from sqlfluff_complexity.change.output import format_diff

_PATH = "models/a #1.sql"
_FILE = FileDelta(_PATH, _PATH, "modified", 0, 3, 3, {"joins": 1}, (), Comparability.COMPATIBLE, ())
_COMPARISON = ComparisonResult((_FILE,), Coverage((".",), True), (), {"modified": 1})
_GATE = GateResult(GateStatus.FAIL, (GateDecision(_PATH, GateStatus.FAIL, ("above budget",)),))


def test_console() -> None:
    assert format_diff(_COMPARISON, _GATE, "console") == (
        "Before After Delta Status     Context      Path\n"
        "     0     3    +3 modified   compatible   models/a #1.sql\n"
        "Gate: fail\n"
        "  models/a #1.sql fail: above budget"
    )


def test_unknown_json_and_console() -> None:
    file = replace(
        _FILE,
        status="unknown",
        after_score=None,
        delta=None,
        metric_deltas=None,
        comparability=Comparability.UNKNOWN,
        reasons=("parse error",),
    )
    comparison = ComparisonResult((file,), Coverage((".",), False), ("missing evidence",), {})
    text = format_diff(comparison, None, "console")
    assert "0     -     -" in text
    assert "parse error\nPartial coverage\nmissing evidence" in text
    assert "pass" not in text
    assert json.loads(format_diff(comparison, None, "json")) == {
        "schema_version": "1.0",
        "comparison": {
            "coverage": {"roots": ["."], "complete": False, "added": [], "deleted": []},
            "files": [
                {
                    "base_path": _PATH,
                    "head_path": _PATH,
                    "status": "unknown",
                    "before_score": 0,
                    "after_score": None,
                    "delta": None,
                    "before_metrics": None,
                    "after_metrics": None,
                    "metric_deltas": None,
                    "finding_changes": [],
                    "comparability": "unknown",
                    "reasons": ["parse error"],
                }
            ],
            "summary": {},
            "diagnostics": ["missing evidence"],
            "structural_events": [],
        },
        "gate": None,
    }


def _sample() -> ComparisonResult:
    identity = FindingIdentity("CPX_C102", "joins", "file", "1:abc", "exact")
    changed = FindingChange(identity, "worsened", (2,), (3,))
    resolved = replace(changed, status="resolved", after_values=())
    deleted = replace(
        _FILE,
        head_path=None,
        status="deleted",
        base_path="old.sql",
        delta=None,
        after_score=None,
        finding_changes=(resolved,),
    )
    event = ChangeEvent("join_type_changed", "statement:1", (1, 1), (2, 5), "high", "JOIN", _PATH)
    return replace(_COMPARISON, files=(replace(_FILE, finding_changes=(changed,)), deleted), structural_events=(event,))


def test_sarif_head_anchors_and_summary() -> None:
    payload = json.loads(format_diff(_sample(), _GATE, "sarif"))
    assert payload["version"] == "2.1.0"
    assert payload["$schema"].endswith("sarif-2.1.0.json")
    (run,) = payload["runs"]
    driver = run["tool"]["driver"]
    assert driver["name"] == "sqlfluff-complexity"
    assert [rule["id"] for rule in driver["rules"]] == ["CPX_C102", "CPX_GATE", "CPX_SCORE_INCREASE", "CPX_STRUCTURE"]
    score, finding, gate, structure = run["results"]
    assert score["message"] == {"text": "Score increased by 3"}
    assert finding == {
        "ruleId": "CPX_C102",
        "message": {"text": "joins finding worsened"},
        "level": "warning",
        "locations": [{"physicalLocation": {"artifactLocation": {"uri": "models/a%20%231.sql"}}}],
        "partialFingerprints": {"cpx/1": "1:abc"},
    }
    assert gate["level"] == "error"
    assert structure["locations"][0]["physicalLocation"]["region"] == {"startLine": 2, "startColumn": 5}
    assert "old.sql" not in json.dumps(run["results"])
    assert run["properties"]["comparison"]["files"][1]["finding_changes"][0]["status"] == "resolved"
    assert run["properties"]["gate"]["status"] == "fail"


@pytest.mark.parametrize("output_format", ["console", "json", "sarif"])
def test_repeated_render(output_format: str) -> None:
    assert format_diff(_sample(), _GATE, output_format) == format_diff(_sample(), _GATE, output_format)


def test_invalid_format() -> None:
    with pytest.raises(ValueError, match="Unsupported diff format"):
        format_diff(_COMPARISON, None, "html")
