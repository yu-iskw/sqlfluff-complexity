"""Deterministic, SQL-free presentations of a change comparison."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import fields, is_dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from sqlfluff_complexity.change.contracts import (
    FINGERPRINT_VERSION,
    SCHEMA_VERSION,
    Comparability,
    GateStatus,
)
from sqlfluff_complexity.reporting.sarif import SARIF_SCHEMA_URL

if TYPE_CHECKING:
    from sqlfluff_complexity.change.contracts import ComparisonResult, FileDelta, GateResult


def _encode(value: object) -> object:
    """Support immutable dataclasses and mappings without copying mapping proxies."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return dict(value)
    if is_dataclass(value) and not isinstance(value, type):
        return {item.name: getattr(value, item.name) for item in fields(value)}
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def _row(file: FileDelta) -> str:
    path = file.head_path or file.base_path
    if file.status == "renamed":
        path = f"{file.base_path} -> {file.head_path}"
    before = "-" if file.before_score is None else str(file.before_score)
    after = "-" if file.after_score is None else str(file.after_score)
    delta = "-" if file.delta is None else f"{file.delta:+d}"
    return f"{before:>6} {after:>5} {delta:>5} {file.status:<10} {file.comparability.value:<12} {path}"


def _console(comparison: ComparisonResult, gate: GateResult | None) -> str:
    lines = ["Before After Delta Status     Context      Path"]
    for file in comparison.files:
        lines.append(_row(file))
        lines.extend(f"  {reason}" for reason in file.reasons)
        lines.extend(
            f"  {change.identity.rule_id} {change.status}"
            for change in file.finding_changes
            if change.status != "persisting"
        )
    for event in comparison.structural_events:
        path = event.path or "-"
        lines.append(f"{path} {event.scope} {event.kind} ({event.reason})")
    if not comparison.coverage.complete:
        lines.append("Partial coverage")
    lines.extend(comparison.diagnostics)
    if gate:
        lines.append(f"Gate: {gate.status.value}")
        lines.extend(gate.diagnostics)
        for decision in filter(lambda d: d.reasons, gate.decisions):
            reasons = ", ".join(decision.reasons)
            lines.append(f"  {decision.path} {decision.status.value}: {reasons}")
    return "\n".join(lines)


def _result(
    path: str, rule: str, message: str, level: str = "warning", position: tuple[int, int] | None = None
) -> dict[str, Any]:
    location: dict[str, Any] = {"artifactLocation": {"uri": quote(path)}}
    if position:
        location["region"] = {"startLine": position[0], "startColumn": position[1]}
    return {
        "level": level,
        "ruleId": rule,
        "message": {"text": message},
        "locations": [{"physicalLocation": location}],
    }


def _regressions(file: FileDelta) -> list[dict[str, Any]]:
    path = file.head_path
    if not path or file.comparability != Comparability.COMPATIBLE:
        return []
    results = []
    if file.delta is not None and file.delta > 0:
        results.append(_result(path, "CPX_SCORE_INCREASE", f"Score increased by {file.delta}"))
    for change in file.finding_changes:
        if change.status not in ("new", "worsened") or change.ambiguous:
            continue
        identity = change.identity
        result = _result(path, identity.rule_id, f"{identity.metric} finding {change.status}")
        result["partialFingerprints"] = {f"cpx/{FINGERPRINT_VERSION}": identity.fingerprint}
        results.append(result)
    return results


def _sarif(comparison: ComparisonResult, gate: GateResult | None) -> dict[str, Any]:
    heads = {file.head_path for file in comparison.files if file.head_path}
    results = [result for file in comparison.files for result in _regressions(file)]
    if gate:
        results.extend(
            _result(decision.path, "CPX_GATE", ", ".join(decision.reasons) or "Policy failure", "error")
            for decision in gate.decisions
            if decision.path in heads and decision.status == GateStatus.FAIL
        )
    results.extend(
        _result(event.path, "CPX_STRUCTURE", event.kind, "note", event.after_location)
        for event in comparison.structural_events
        if event.path and event.path in heads and event.after_location and event.confidence == "high"
    )
    rules = [{"id": rule} for rule in sorted({result["ruleId"] for result in results})]
    run = {
        "tool": {"driver": {"name": "sqlfluff-complexity", "rules": rules}},
        "results": results,
        "properties": {"comparison": comparison, "gate": gate, "schema_version": SCHEMA_VERSION},
    }
    return {"$schema": SARIF_SCHEMA_URL, "version": "2.1.0", "runs": [run]}


def format_diff(comparison: ComparisonResult, gate: GateResult | None, output_format: str) -> str:
    """Render an advisory or gated diff without a trailing newline."""
    if output_format == "console":
        return _console(comparison, gate)
    if output_format == "json":
        payload = {"schema_version": SCHEMA_VERSION, "comparison": comparison, "gate": gate}
    elif output_format == "sarif":
        payload = _sarif(comparison, gate)
    else:
        raise ValueError(f"Unsupported diff format: {output_format}")
    return json.dumps(payload, default=_encode, sort_keys=True, indent=2, allow_nan=False)
