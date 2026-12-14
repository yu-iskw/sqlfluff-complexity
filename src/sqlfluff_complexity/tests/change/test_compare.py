"""Path matching, evidence limits, and independent totals."""

from dataclasses import replace

import pytest

from sqlfluff_complexity.change.compare import compare_snapshots
from sqlfluff_complexity.change.contracts import Comparability, Finding
from sqlfluff_complexity.tests.change.contract_fixtures import entry, scenarios, snapshot


def test_separate_totals_and_order() -> None:
    a, b, c = entry("a", 85), entry("b", 20), entry("c", 10)
    after = snapshot(entry("a", 72), entry("b", 25), entry("d", 12))
    result = compare_snapshots(snapshot(c, b, a), after)
    assert result == compare_snapshots(snapshot(a, b, c), after)
    assert [item.delta for item in result.files] == [-13, 5, None, None]
    assert [item.status for item in result.files] == ["modified", "modified", "deleted", "added"]
    assert result.summary["matched_delta"] == -8
    assert result.summary["added_score"] == 12
    assert result.summary["deleted_score"] == 10
    assert result.summary["comparable_pairs"] == 2


def test_rename_retains_observations() -> None:
    left = replace(entry("a", 0), findings=(Finding("C102", "joins", 9, "file"),))
    right = replace(left, path="b", metrics={"joins": 2}, findings=(Finding("C102", "joins", 10, "file"),))
    (item,) = compare_snapshots(snapshot(left), snapshot(right), {"a": "b"}).files
    assert item.status == "renamed"
    assert item.delta == 0
    assert item.metric_deltas == {"joins": 2}
    assert item.finding_changes[0].status == "worsened"
    assert compare_snapshots(snapshot(left), snapshot(left)).files[0].status == "unchanged"
    modified = replace(right, path="a")
    assert compare_snapshots(snapshot(left), snapshot(modified)).files[0].status == "modified"


@pytest.mark.parametrize("mapping", [{"a": "z"}, {"a": "b", "c": "b"}, {"a": "d"}, {"x": "b"}, {"d": "b"}])
def test_reject_rename_collision(mapping: dict[str, str]) -> None:
    base = snapshot(entry("a", 2), entry("c", 4), entry("d", 5))
    with pytest.raises(ValueError, match="Rename"):
        compare_snapshots(base, snapshot(entry("b", 1), entry("d", 1)), mapping)


@pytest.mark.parametrize("path", ["a/../b", "/abs", "C:/abs", "a\\b", "a//b", "./a", ""])
def test_reject_ambiguous_paths(path: str) -> None:
    with pytest.raises(ValueError, match="path"):
        compare_snapshots(snapshot(entry(path, 1)), snapshot())


def test_explicit_inventory_and_partial() -> None:
    data = scenarios()
    result = compare_snapshots(data["base"], data["partial"])
    assert not result.coverage.complete
    assert result.summary["unknown"] == 2
    assert result.summary["matched_delta"] == -13
    explicit = compare_snapshots(data["base"], data["partial"], deleted=["old.sql"], added=["new.sql"])
    assert explicit.summary["deleted"] == explicit.summary["added"] == 1
    mismatch = replace(data["head"], roots=("models",))
    assert compare_snapshots(data["base"], mismatch).summary["unknown"] == 2
    with pytest.raises(ValueError, match="Conflicting"):
        compare_snapshots(data["base"], data["partial"], deleted=["a.sql"])


@pytest.mark.parametrize("variant", ["legacy", "policy", "error"])
def test_no_arithmetic_without_evidence(variant: str) -> None:
    data = scenarios()
    first = compare_snapshots(data["base"], data[variant]).files[0]
    assert first.status == "unknown"
    assert first.delta is None
    assert first.metric_deltas is None
    assert first.before_score == 85
    assert first.after_score == (None if variant == "error" else 72)
    assert first.reasons


def test_parser_and_metric_provenance() -> None:
    before = snapshot(entry("a", 1))
    for after in (replace(before, sqlfluff_version="5"), replace(before, metric_version="2")):
        result = compare_snapshots(before, after)
        assert result.files[0].comparability == Comparability.INCOMPATIBLE
        assert result.files[0].delta is None
        assert result.summary["incompatible"] == 1
