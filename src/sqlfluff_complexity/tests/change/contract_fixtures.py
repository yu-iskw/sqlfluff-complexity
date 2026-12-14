"""Small, parser-free snapshots for comparison tests."""

from dataclasses import replace

from sqlfluff_complexity.change.contracts import Finding, Snapshot, SnapshotEntry


def entry(path: str, score: int | None) -> SnapshotEntry:
    """Build an observed file or an explicit parse error."""
    if score is None:
        return SnapshotEntry(path, None, None, errors=("parse",))
    return SnapshotEntry(path, score, {"joins": 0}, policy_digest="policy")


def snapshot(*entries: SnapshotEntry) -> Snapshot:
    """Declare a complete, comparable inventory."""
    return Snapshot("1.0", "v", "1", "1", "context", "full", {e.path: e for e in entries}, (".",), "4", "ansi")


def scenarios() -> dict[str, Snapshot]:
    """Return the reference progressive pass and uncertain variants."""
    stable = entry("b.sql", 20)
    model = entry("a.sql", 72)
    head = snapshot(model, stable, entry("new.sql", 45))
    return {
        "base": snapshot(entry("a.sql", 85), stable, entry("old.sql", 0)),
        "head": head,
        "partial": replace(head, completeness="partial"),
        "legacy": replace(head, schema_version="1.1", context_digest=None),
        "error": snapshot(entry("a.sql", None)),
        "policy": snapshot(replace(model, policy_digest="changed")),
        "repeated": snapshot(replace(model, findings=(Finding("C001", "joins", 5),) * 2)),
    }
