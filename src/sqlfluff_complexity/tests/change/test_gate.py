"""Enforce budgets per file and independently from finding regression checks."""

from dataclasses import replace

import pytest

from sqlfluff_complexity.change.compare import compare_snapshots
from sqlfluff_complexity.change.contracts import Finding, GatePolicy, GateStatus
from sqlfluff_complexity.change.gate import evaluate_gate
from sqlfluff_complexity.tests.change.contract_fixtures import entry, scenarios, snapshot


@pytest.mark.parametrize(
    ("before", "after", "absolute", "progressive", "delta"),
    [
        (85, 72, "fail", "pass", "pass"),
        (85, 85, "fail", "pass", "pass"),
        (85, 86, "fail", "fail", "pass"),
        (55, 61, "fail", "fail", "fail"),
        (55, 60, "pass", "pass", "pass"),
        (40, 44, "pass", "pass", "pass"),
        (0, 6, "pass", "pass", "fail"),
        (None, 61, "fail", "fail", "fail"),
        (None, 60, "pass", "pass", "pass"),
        (85, None, "pass", "pass", "pass"),
    ],
)
def test_budget_modes(before: int | None, after: int | None, absolute: str, progressive: str, delta: str) -> None:
    base = snapshot() if before is None else snapshot(entry("a", before))
    head = snapshot() if after is None else snapshot(entry("a", after))
    comparison = compare_snapshots(base, head)
    for mode, expected in (("absolute", absolute), ("progressive", progressive), ("delta", delta)):
        assert evaluate_gate(comparison, GatePolicy(mode, 60, 5)).status.value == expected


def test_other_improvements_cannot_offset_regressions() -> None:
    data = scenarios()
    policy = GatePolicy("progressive", 60)
    assert evaluate_gate(compare_snapshots(data["base"], data["head"]), policy).status == GateStatus.PASSED
    base = snapshot(entry("b", 70), entry("a", 85))
    head = snapshot(entry("a", 86), entry("b", 20))
    comparison = compare_snapshots(base, head)
    assert comparison.summary["matched_delta"] < 0
    result = evaluate_gate(comparison, policy)
    assert result.status == GateStatus.FAIL
    assert [d.path for d in result.decisions] == ["a", "b"]
    assert result.decisions[0].reasons == ("exceeded:score",)
    assert result == evaluate_gate(replace(comparison, files=comparison.files[::-1]), policy)


def test_error_precedence_and_advisory() -> None:
    comparison = compare_snapshots(snapshot(entry("b", 30)), snapshot(entry("b", None), entry("a", 70)))
    result = evaluate_gate(comparison, GatePolicy("progressive", 60))
    assert result.status == GateStatus.INDETERMINATE
    assert [d.status for d in result.decisions] == [GateStatus.FAIL, GateStatus.INDETERMINATE]
    assert evaluate_gate(comparison, GatePolicy("advisory", 60)).status == GateStatus.PASSED


@pytest.mark.parametrize("name", ["partial", "policy", "legacy", "error"])
def test_uncertainty(name: str) -> None:
    data = scenarios()
    comparison = compare_snapshots(data["base"], data[name])
    assert evaluate_gate(comparison, GatePolicy("absolute", 60)).status == GateStatus.INDETERMINATE


def test_scope_and_metric_limits() -> None:
    policy = GatePolicy("progressive", 60, metric_budgets={"joins": 2})
    assert evaluate_gate(compare_snapshots(snapshot(), snapshot()), policy).status == GateStatus.INDETERMINATE
    left = replace(snapshot(entry("models/a", 20)), roots=("models",))
    right = replace(snapshot(replace(entry("models/a", 20), metrics={"joins": 3})), roots=left.roots)
    comparison = compare_snapshots(left, right)
    assert evaluate_gate(comparison, policy).status == GateStatus.FAIL
    assert evaluate_gate(comparison, replace(policy, metric_budgets={"joins": 3})).status == GateStatus.PASSED
    unknown = replace(policy, metric_budgets={"ctes": 3})
    assert evaluate_gate(comparison, unknown).status == GateStatus.INDETERMINATE


@pytest.mark.parametrize(
    ("anchor", "count", "actual", "status"),
    [
        ("file", 1, 10, "fail"),
        ("file", 1, 9, "pass"),
        ("file", 1, 8, "pass"),
        (None, 1, 9, "indeterminate"),
        (None, 2, 9, "fail"),
        (None, 0, 9, "pass"),
        ("file", 1, None, "indeterminate"),
    ],
)
def test_findings(anchor: str | None, count: int, actual: int | None, status: str) -> None:
    finding = Finding("C102", "joins", 9, anchor)
    left = replace(entry("a", 50), findings=(finding,))
    right = replace(left, findings=(replace(finding, actual=actual),) * count)
    comparison = compare_snapshots(snapshot(left), snapshot(right))
    policy = GatePolicy("progressive", 60)
    assert evaluate_gate(comparison, policy).status.value == status
    assert evaluate_gate(comparison, replace(policy, enforce_findings=False)).status == GateStatus.PASSED
    assert evaluate_gate(compare_snapshots(snapshot(), snapshot(left)), policy).status == GateStatus.FAIL


@pytest.mark.parametrize(
    "policy",
    [
        GatePolicy("typo", 60),
        GatePolicy("absolute", False),
        GatePolicy("delta", 10, -1),
        GatePolicy("progressive", 60, metric_budgets={"joins": True}),
    ],
)
def test_invalid_policy(policy: GatePolicy) -> None:
    with pytest.raises(ValueError, match=r"gate mode|thresholds"):
        evaluate_gate(compare_snapshots(snapshot(), snapshot()), policy)
