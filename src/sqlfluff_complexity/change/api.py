"""Public API for comparing saved snapshots and trusted local Git refs."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from sqlfluff_complexity.change.classify import classify_changes
from sqlfluff_complexity.change.compare import compare_snapshots
from sqlfluff_complexity.change.contracts import ComparisonResult, GatePolicy
from sqlfluff_complexity.change.gate import evaluate_gate
from sqlfluff_complexity.change.git import analyze_refs
from sqlfluff_complexity.change.snapshot import capture_snapshot, load_snapshot, serialize_snapshot

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "GatePolicy",
    "capture_snapshot",
    "compare_refs",
    "compare_reports",
    "compare_snapshots",
    "evaluate_gate",
    "load_snapshot",
    "serialize_snapshot",
]


def compare_reports(
    base: Path, head: Path, *, base_root: Path | None = None, head_root: Path | None = None
) -> ComparisonResult:
    """Compare two local JSON files without checking out or compiling SQL."""
    return compare_snapshots(load_snapshot(base, root=base_root), load_snapshot(head, root=head_root))


def compare_refs(
    repo: Path,
    refs: tuple[str, str],
    *,
    dialect: str,
    paths: tuple[str, ...] = (".",),
    trusted_templating: bool = False,
) -> ComparisonResult:
    """Compare isolated Git trees and classify paired sources using SQLFluff."""
    pair = analyze_refs(
        repo,
        *refs,
        dialect=dialect,
        paths=paths,
        trusted_templating=trusted_templating,
        include_sources=True,
    )
    result = compare_snapshots(pair.base, pair.head, pair.renames, added=pair.added, deleted=pair.deleted)
    events = []
    for path, (before, after) in sorted(pair.sources.items()):
        if before == after:
            continue
        changes = classify_changes(before, after, dialect=dialect, templated=trusted_templating)
        events.extend(replace(event, path=path) for event in changes)
    return replace(
        result, structural_events=tuple(events), diagnostics=tuple(sorted(set(result.diagnostics + pair.diagnostics)))
    )
