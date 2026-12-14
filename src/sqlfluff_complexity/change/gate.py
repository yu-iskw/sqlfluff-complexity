"""Evaluate explicit file-level limits against a comparison without reading configuration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlfluff_complexity.change.contracts import Comparability, GateDecision, GateResult, GateStatus

if TYPE_CHECKING:
    from sqlfluff_complexity.change.contracts import ComparisonResult, FileDelta, FindingChange, GatePolicy


def _validate(policy: GatePolicy) -> None:
    if policy.mode not in ("advisory", "absolute", "progressive", "delta"):
        raise ValueError(f"Unknown gate mode: {policy.mode}")
    if not isinstance(policy.enforce_findings, bool):
        raise TypeError("enforce_findings must be a boolean")
    for value in (policy.budget, policy.allowed_delta, *policy.metric_budgets.values()):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("Gate thresholds must be non-negative integers")


def _limit(before: int | None, budget: int, policy: GatePolicy) -> int:
    if before is None or policy.mode == "absolute":
        return budget
    if policy.mode == "progressive":
        return max(before, budget)
    return before + policy.allowed_delta


def _check_limits(item: FileDelta, policy: GatePolicy, failures: list[str], missing: list[str]) -> None:
    checks = [("score", item.before_score, item.after_score, policy.budget)]
    checks.extend(
        (f"metric:{name}", (item.before_metrics or {}).get(name), (item.after_metrics or {}).get(name), budget)
        for name, budget in policy.metric_budgets.items()
    )
    for key, before, after, budget in checks:
        if after is None or (item.status != "added" and before is None):
            missing.append(f"missing:{key}")
        elif after > _limit(before, budget, policy):
            failures.append(f"exceeded:{key}")


def _check_finding(change: FindingChange, failures: list[str], missing: list[str]) -> None:
    key = change.identity.fingerprint
    if len(change.after_values) > len(change.before_values) or change.status == "new":
        failures.append(f"new_finding:{key}")
    elif change.after_values and (change.ambiguous or change.status == "ambiguous"):
        missing.append(f"ambiguous_finding:{key}")
    elif change.status == "worsened":
        failures.append(f"worsened_finding:{key}")


def _outcome(*, uncertain: bool, failed: bool) -> GateStatus:
    if uncertain:
        return GateStatus.INDETERMINATE
    return GateStatus.FAIL if failed else GateStatus.PASSED


def _decide(item: FileDelta, policy: GatePolicy) -> GateDecision:
    path = item.head_path or item.base_path or ""
    if item.comparability != Comparability.COMPATIBLE or item.status == "unknown":
        reasons = item.reasons or ("unknown_evidence",)
        return GateDecision(path, GateStatus.INDETERMINATE, reasons)
    if item.status == "deleted":
        return GateDecision(path, GateStatus.PASSED, ("deleted",))
    failures: list[str] = []
    missing: list[str] = []
    _check_limits(item, policy, failures, missing)
    if policy.enforce_findings:
        for change in item.finding_changes:
            _check_finding(change, failures, missing)
    status = _outcome(uncertain=bool(missing), failed=bool(failures))
    return GateDecision(path, status, tuple(sorted(failures + missing)) or ("within_policy",))


def evaluate_gate(comparison: ComparisonResult, policy: GatePolicy) -> GateResult:
    """Require complete selected coverage, retaining failures alongside missing evidence.

    Advisory mode returns a nonblocking outcome without certifying individual files.
    Strict modes apply score, optional metric and finding checks independently.
    """
    _validate(policy)
    if policy.mode == "advisory":
        return GateResult(GateStatus.PASSED, (), ("advisory", *comparison.diagnostics))
    diagnostics = set(comparison.diagnostics)
    if not comparison.coverage.complete or not comparison.coverage.roots:
        diagnostics.add("incomplete_inventory")
    if not comparison.files:
        diagnostics.add("empty_scope")
    decisions = tuple(sorted((_decide(item, policy) for item in comparison.files), key=lambda d: d.path))
    statuses = {decision.status for decision in decisions}
    status = _outcome(
        uncertain=bool(diagnostics) or GateStatus.INDETERMINATE in statuses, failed=GateStatus.FAIL in statuses
    )
    return GateResult(status, decisions, tuple(sorted(diagnostics)))
