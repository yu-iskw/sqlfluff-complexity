"""Versioned finding identity, independent of report presentation."""

from dataclasses import replace

import pytest

from sqlfluff_complexity.change.contracts import FINGERPRINT_VERSION, Finding
from sqlfluff_complexity.change.fingerprints import fingerprint, match_findings
from sqlfluff_complexity.core.messages.findings import ComplexityFinding, SourceLocation
from sqlfluff_complexity.core.model.metrics import ComplexityMetrics


def test_report_identity_golden() -> None:
    original = ComplexityFinding(
        "CPX_C102",
        "joins",
        "SELECT 'secret'",
        "simplify",
        SourceLocation("/base/a.sql", 10, 1),
        ComplexityMetrics(),
        9,
        8,
        (),
        "warning",
    )
    moved = replace(
        original,
        location=SourceLocation("/head/b.sql", 20, 3),
        score=10,
        threshold=7,
        message="-- shifted\nSELECT   'changed'",
        level="error",
        aggregate_score=18,
    )
    identity = fingerprint(original, scope_anchor="file")
    assert identity == fingerprint(moved, scope_anchor=" file ")
    assert identity.fingerprint == (
        f"{FINGERPRINT_VERSION}:bd4bfa46961c361ef609a58d30d0bf3308c96a105fc99f74b6a19e51efa0ea69"
    )
    assert "secret" not in repr(identity)
    assert fingerprint(original).confidence == "grouped"


@pytest.mark.parametrize(("value", "status"), [(9, "persisting"), (10, "worsened"), (8, "improved")])
def test_trusted_anchor(value: int, status: str) -> None:
    finding = Finding("CPX_C102", "joins", 9, "file")
    (change,) = match_findings([finding], [replace(finding, actual=value)])
    assert change.status == status
    assert not change.ambiguous
    changes = match_findings([finding], [replace(finding, scope_anchor="other")])
    assert {item.status for item in changes} == {"new", "resolved"}


@pytest.mark.parametrize("anchor", [None, "repeated"])
def test_multiset(anchor: str | None) -> None:
    first = Finding("CPX_C102", "joins", 9, anchor)
    second = replace(first, actual=7)
    (change,) = match_findings([first, second], [first])
    assert change.ambiguous
    assert change.status == "ambiguous"
    assert change.before_values == (7, 9)
    assert change.after_values == (9,)
    assert match_findings([second, first], [first]) == (change,)


def test_legacy_and_analysis_errors() -> None:
    legacy = Finding("CPX_C102", "joins", 9)
    assert match_findings([legacy], [legacy])[0].ambiguous
    with pytest.raises(ValueError, match="Parse errors"):
        fingerprint(replace(legacy, rule_id="CPX_PARSE_ERROR"))
