"""Compare observable file rollups, without inferring SQL identity from equal scores."""

from __future__ import annotations

from collections import Counter
from pathlib import PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING

from sqlfluff_complexity.change.contracts import (
    Comparability,
    ComparisonResult,
    Coverage,
    FileDelta,
)
from sqlfluff_complexity.change.fingerprints import match_findings

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

    from sqlfluff_complexity.change.contracts import Snapshot, SnapshotEntry


def _validate_paths(paths: Iterable[str]) -> None:
    for path in paths:
        posix = PurePosixPath(path)
        if not posix.name or posix.as_posix() != path or ".." in posix.parts:
            raise ValueError(f"Noncanonical path: {path!r}")
        if PureWindowsPath(path).anchor or "\\" in path or "\0" in path:
            raise ValueError(f"Expected repository-relative POSIX path: {path!r}")


def _validate_inventory(base: Snapshot, head: Snapshot, renames: Mapping[str, str], coverage: Coverage) -> None:
    _validate_paths(base.entries)
    _validate_paths(head.entries)
    removed = base.entries.keys() - head.entries.keys()
    introduced = head.entries.keys() - base.entries.keys()
    targets = set(renames.values())
    if len(targets) != len(renames) or not (renames.keys() <= removed and targets <= introduced):
        raise ValueError("Rename requires unique, noncolliding base and head paths")
    if not set(coverage.added) <= introduced - targets:
        raise ValueError("Conflicting addition inventory")
    if not set(coverage.deleted) <= removed - renames.keys():
        raise ValueError("Conflicting deletion inventory")


def _context(base: Snapshot, head: Snapshot) -> tuple[str, ...]:
    reasons = []
    for key in (
        "tool_version",
        "metric_version",
        "fingerprint_version",
        "sqlfluff_version",
        "dialect",
        "context_digest",
    ):
        left, right = getattr(base, key), getattr(head, key)
        if not left or not right:
            reasons.append(f"missing_{key}")
        elif left != right:
            reasons.append(f"changed_{key}")
    return tuple(reasons)


def _issues(entry: SnapshotEntry) -> tuple[str, ...]:
    reasons = []
    if entry.errors or any(f.rule_id == "CPX_PARSE_ERROR" for f in entry.findings):
        reasons.append("analysis_error")
    if entry.score is None or entry.metrics is None:
        reasons.append("missing_measurements")
    if not entry.policy_digest:
        reasons.append("missing_policy")
    return tuple(reasons)


def _comparability(reasons: tuple[str, ...]) -> Comparability:
    if any(reason.startswith("changed_") for reason in reasons):
        return Comparability.INCOMPATIBLE
    return Comparability.UNKNOWN if reasons else Comparability.COMPATIBLE


def _pair_issues(left: SnapshotEntry, right: SnapshotEntry, context: tuple[str, ...]) -> tuple[str, ...]:
    reasons = set(context + _issues(left) + _issues(right))
    if left.policy_digest and right.policy_digest and left.policy_digest != right.policy_digest:
        reasons.add("changed_policy")
    if left.metrics is not None and right.metrics is not None and left.metrics.keys() != right.metrics.keys():
        reasons.add("changed_metrics_schema")
    return tuple(sorted(reasons))


def _matched(left: SnapshotEntry, right: SnapshotEntry, context: tuple[str, ...]) -> FileDelta:
    reasons = _pair_issues(left, right, context)
    status = "unknown"
    delta = metrics = None
    changes = ()
    if not reasons and left.score is not None and right.score is not None:
        delta = right.score - left.score
        metrics = {k: value - (left.metrics or {})[k] for k, value in (right.metrics or {}).items()}
        changes = match_findings(left.findings, right.findings)
        changed = any(item.before_values != item.after_values for item in changes)
        status = "modified" if delta or any(metrics.values()) or changed else "unchanged"
    if left.path != right.path:
        status = "renamed"
    return FileDelta(
        left.path,
        right.path,
        status,
        left.score,
        right.score,
        delta,
        metrics,
        changes,
        _comparability(reasons),
        reasons,
        left.metrics,
        right.metrics,
    )


def _unmatched(entry: SnapshotEntry, *, addition: bool, coverage: Coverage, context: tuple[str, ...]) -> FileDelta:
    known = coverage.complete or entry.path in (coverage.added if addition else coverage.deleted)
    reasons = context + _issues(entry) if known else ("uncertain_inventory",)
    status = "added" if addition else "deleted"
    changes = ()
    if not reasons:
        changes = match_findings((), entry.findings) if addition else match_findings(entry.findings, ())
    return FileDelta(
        None if addition else entry.path,
        entry.path if addition else None,
        status if known else "unknown",
        None if addition else entry.score,
        entry.score if addition else None,
        None,
        None,
        changes,
        _comparability(reasons),
        reasons,
        None if addition else entry.metrics,
        entry.metrics if addition else None,
    )


def _summary(files: tuple[FileDelta, ...]) -> dict[str, int]:
    counts = Counter(item.status for item in files)
    statuses = ("added", "deleted", "modified", "unchanged", "renamed", "unknown")
    result = {key: counts[key] for key in statuses}
    valid = [item for item in files if item.comparability == Comparability.COMPATIBLE]
    result.update(
        incompatible=sum(item.comparability == Comparability.INCOMPATIBLE for item in files),
        unknown_context=sum(item.comparability == Comparability.UNKNOWN for item in files),
        comparable_pairs=sum(item.delta is not None for item in files),
        matched_delta=sum(item.delta for item in files if item.delta is not None),
        added_score=sum(item.after_score for item in valid if item.status == "added" and item.after_score is not None),
        deleted_score=sum(
            item.before_score for item in valid if item.status == "deleted" and item.before_score is not None
        ),
    )
    return result


def _compare_files(
    base: Snapshot, head: Snapshot, renames: Mapping[str, str], coverage: Coverage
) -> tuple[FileDelta, ...]:
    context = _context(base, head)
    files = []
    for path, left in base.entries.items():
        right = head.entries.get(renames.get(path, path))
        if right is None:
            files.append(_unmatched(left, addition=False, coverage=coverage, context=context))
        else:
            files.append(_matched(left, right, context))
    files.extend(
        _unmatched(head.entries[path], addition=True, coverage=coverage, context=context)
        for path in head.entries.keys() - base.entries.keys() - set(renames.values())
    )
    return tuple(sorted(files, key=lambda item: item.head_path or item.base_path or ""))


def compare_snapshots(
    base: Snapshot,
    head: Snapshot,
    rename_map: Mapping[str, str] | None = None,
    *,
    added: Iterable[str] = (),
    deleted: Iterable[str] = (),
) -> ComparisonResult:
    """Compare same-path and explicitly renamed files, trusting only explicit inventories.

    Supply added/deleted only when proved independently (e.g. Git). A partial
    scan remains partial even with individual path changes established.
    """
    roots = tuple(sorted(base.roots)) if set(base.roots) == set(head.roots) else ()
    complete = bool(roots) and base.completeness == head.completeness == "full"
    coverage = Coverage(roots, complete, tuple(sorted(set(added))), tuple(sorted(set(deleted))))
    renames = rename_map or {}
    _validate_inventory(base, head, renames, coverage)
    files = _compare_files(base, head, renames, coverage)
    diagnostics = set(base.diagnostics + head.diagnostics)
    if not complete:
        diagnostics.add("incomplete_inventory")
    return ComparisonResult(files, coverage, tuple(sorted(diagnostics)), _summary(files))
