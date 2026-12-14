"""Match within a caller-selected file pair, independently of paths or coordinates.

Report rollups are file-level. Native lint can instead emit repeated per-scope
findings. Only supply an anchor for a known stable scope, never a snippet, path
or line number. Legacy findings without anchors remain grouped.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import TYPE_CHECKING

from sqlfluff_complexity.change.contracts import (
    FINGERPRINT_VERSION,
    FindingChange,
    FindingIdentity,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from sqlfluff_complexity.change.contracts import Finding
    from sqlfluff_complexity.core.messages.findings import ComplexityFinding


def fingerprint(finding: Finding | ComplexityFinding, *, scope_anchor: str | None = None) -> FindingIdentity:
    """Hash only structural identity, omitting all measured and presentation fields."""
    if finding.rule_id == "CPX_PARSE_ERROR":
        raise ValueError("Parse errors belong in entry.errors")
    anchor = (scope_anchor or getattr(finding, "scope_anchor", None) or "").strip() or None
    fields = (finding.rule_id, finding.metric, getattr(finding, "scope_kind", "file"), anchor)
    encoded = json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    return FindingIdentity(
        finding.rule_id,
        finding.metric,
        anchor,
        f"{FINGERPRINT_VERSION}:{digest}",
        "exact" if anchor else "grouped",
    )


def _groups(findings: Iterable[Finding]) -> dict[FindingIdentity, list[int | None]]:
    groups: dict[FindingIdentity, list[int | None]] = defaultdict(list)
    for finding in findings:
        groups[fingerprint(finding)].append(finding.actual)
    return groups


def _distribution(values: list[int | None]) -> tuple[int | None, ...]:
    return tuple(sorted(values, key=lambda value: (value is None, value or 0)))


def _change(identity: FindingIdentity, base: list[int | None], head: list[int | None]) -> FindingChange:
    ambiguous = not identity.scope_anchor or max(len(base), len(head)) > 1
    status = "persisting"
    if not base or not head:
        status = "new" if head else "resolved"
    elif ambiguous or base[0] is None or head[0] is None:
        status = "ambiguous"
    elif base[0] != head[0]:
        status = "worsened" if head[0] > base[0] else "improved"
    return FindingChange(identity, status, _distribution(base), _distribution(head), ambiguous)


def match_findings(base: Iterable[Finding], head: Iterable[Finding]) -> tuple[FindingChange, ...]:
    """Preserve multiplicities and sorted actuals without pairing repeated identities."""
    before, after = _groups(base), _groups(head)
    keys = sorted(before.keys() | after.keys(), key=lambda key: key.fingerprint)
    return tuple(_change(key, before.get(key, []), after.get(key, [])) for key in keys)
