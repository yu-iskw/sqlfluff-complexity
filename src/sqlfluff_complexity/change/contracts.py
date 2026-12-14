"""Values passed from snapshot capture through comparison to policy and output.

Paths are relative to the selected repository. Locations are one-based (line,
column). A missing observation is None, including when parsing failed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from enum import Enum
from types import MappingProxyType
from typing import Literal

SCHEMA_VERSION = "1.0"
METRIC_VERSION = "1"
FINGERPRINT_VERSION = "1"
Metrics = Mapping[str, int]


class Comparability(Enum):
    """Strength of evidence for a matched pair."""

    COMPATIBLE = "compatible"
    INCOMPATIBLE = "incompatible"
    UNKNOWN = "unknown"


class GateStatus(Enum):
    """Operational uncertainty takes precedence over failure."""

    PASSED = "pass"
    FAIL = "fail"
    INDETERMINATE = "indeterminate"


@dataclass(frozen=True)
class _Record:
    """Freeze mapping inputs whose values are scalars or immutable records."""

    def __post_init__(self) -> None:
        for item in fields(self):
            value = getattr(self, item.name)
            if isinstance(value, Mapping):
                object.__setattr__(self, item.name, MappingProxyType(dict(sorted(value.items()))))
            elif isinstance(value, list):
                object.__setattr__(self, item.name, tuple(value))


@dataclass(frozen=True)
class Finding(_Record):
    """An observation before fingerprinting."""

    rule_id: str
    metric: str
    actual: int | None
    scope_anchor: str | None = None
    scope_kind: str = "file"


@dataclass(frozen=True)
class SnapshotEntry(_Record):
    """File rollup under the resolved per-file policy."""

    path: str
    score: int | None
    metrics: Metrics | None
    findings: tuple[Finding, ...] = ()
    errors: tuple[str, ...] = ()
    policy_digest: str | None = None
    templater: str | None = None
    weights: Metrics | None = None
    thresholds: Mapping[str, int | str] | None = None


@dataclass(frozen=True)
class Snapshot(_Record):
    """Inventory and provenance, with unknown versions for legacy inputs."""

    schema_version: str
    tool_version: str | None
    metric_version: str | None
    fingerprint_version: str | None
    context_digest: str | None
    completeness: Literal["full", "partial"]
    entries: Mapping[str, SnapshotEntry]
    roots: tuple[str, ...] = ()
    sqlfluff_version: str | None = None
    dialect: str | None = None
    diagnostics: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        super().__post_init__()
        if any(key != entry.path for key, entry in self.entries.items()):
            raise ValueError("Snapshot entry key must match its path")


@dataclass(frozen=True)
class FindingIdentity(_Record):
    """Identity within one matched file pair."""

    rule_id: str
    metric: str
    scope_anchor: str | None
    fingerprint: str
    confidence: str


@dataclass(frozen=True)
class FindingChange(_Record):
    """Groups preserve repeated findings without arbitrary pair assignment."""

    identity: FindingIdentity
    status: str
    before_values: tuple[int | None, ...]
    after_values: tuple[int | None, ...]
    ambiguous: bool = False


@dataclass(frozen=True)
class FileDelta(_Record):
    """Signed arithmetic is available only for comparable observations."""

    base_path: str | None
    head_path: str | None
    status: str
    before_score: int | None
    after_score: int | None
    delta: int | None
    metric_deltas: Metrics | None
    finding_changes: tuple[FindingChange, ...]
    comparability: Comparability
    reasons: tuple[str, ...]
    before_metrics: Metrics | None = None
    after_metrics: Metrics | None = None


@dataclass(frozen=True)
class ChangeEvent(_Record):
    """Structural evidence without semantic guarantees."""

    kind: str
    scope: str
    before_location: tuple[int, int] | None
    after_location: tuple[int, int] | None
    confidence: str
    reason: str
    path: str | None = None


@dataclass(frozen=True)
class Coverage(_Record):
    """Inventory evidence independent of observed scores."""

    roots: tuple[str, ...]
    complete: bool
    added: tuple[str, ...] = ()
    deleted: tuple[str, ...] = ()


@dataclass(frozen=True)
class ComparisonResult(_Record):
    """Ordered output of compare_snapshots."""

    files: tuple[FileDelta, ...]
    coverage: Coverage
    diagnostics: tuple[str, ...]
    summary: Metrics
    structural_events: tuple[ChangeEvent, ...] = ()


@dataclass(frozen=True)
class GatePolicy(_Record):
    """Explicit inputs to evaluate_gate."""

    mode: str
    budget: int
    allowed_delta: int = 0
    metric_budgets: Metrics = field(default_factory=dict)
    enforce_findings: bool = True


@dataclass(frozen=True)
class GateDecision(_Record):
    """One file's policy outcome."""

    path: str
    status: GateStatus
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class GateResult(_Record):
    """Aggregate and supporting evidence."""

    status: GateStatus
    decisions: tuple[GateDecision, ...]
    diagnostics: tuple[str, ...] = ()
