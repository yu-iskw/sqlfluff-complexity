# Reviewed complexity baselines

A baseline is a versioned JSON file. Generate it on a reviewed commit and store
it alongside that revision or in an access-controlled CI artifact. Select the
same roots and dialect when capturing a candidate.

```python
from pathlib import Path

from sqlfluff_complexity.change.snapshot import capture_snapshot, serialize_snapshot

snapshot = capture_snapshot(Path.cwd(), paths=("models",), dialect="postgres")
Path("baseline-v1.json").write_text(serialize_snapshot(snapshot), encoding="utf-8")
```

Review coverage, analysis errors, effective thresholds, weights and finding
changes before publishing a replacement. Retain the previous artifact with its
commit and CI run for rollback. Regenerate both revisions when policy, parser
or metric versions change. A passing run never updates the baseline.

## Schema and trust

Snapshot schema 1.0 uses an ordered array of entries with repository-relative
POSIX paths, raw counters, scores, file-level findings and errors. Errors carry
null measurements. The envelope records the tool, parser, metric and fingerprint
versions, dialect, selected roots and inventory completeness. SHA-256 over
canonical JSON covers parser version and dialect globally, and the effective
templater, weights and resolved CPX thresholds per entry. A digest checks
consistency. Authenticate artifacts separately in CI.

Capture inventories all SQL files under the selected roots, excluding Git
metadata. Select SQL directories explicitly to avoid virtual environments.
Symlinks and inline configuration are unsupported. Repository SQLFluff files
are combined from root to leaf. The requested dialect overrides local defaults.
Raw SQL is the default. Trusted Jinja is opt-in and has unknown comparability,
as do unverified parser settings. Use pre-generated reports for external macros
or project templaters. Capture omits raw SQL, diagnostic excerpts, environment
variables and arbitrary configuration values.

## Existing reports

`load_snapshot(Path("report.json"), root=Path("/original/checkout"))` reads
a full schema 1.1 report, including parse failures. The explicit absolute root
is required for absolute paths. Findings-only JSON is unsupported. Legacy
reports have partial coverage and unknown provenance even after serialization.
Use them for advisory inspection and recapture the original revision for gates.
