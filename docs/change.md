# Review complexity changes

A report shows the current state. A diff compares file rollups and keeps score,
metric, finding and structural changes separate. File rollups can differ from
[per-scope lint results](adr/0007-lint-scope-vs-report-file-rollup.md).

## Capture and compare offline

Run these commands with the same installed tool and SQLFluff versions. The
two directories are local copies of the reviewed and proposed revisions.

```sh
sqlfluff-complexity baseline --repo ./reviewed --path models --dialect postgres --output base.json
sqlfluff-complexity baseline --repo ./proposed --path models --dialect postgres --output head.json
sqlfluff-complexity diff --base-report base.json --head-report head.json
sqlfluff-complexity diff --base-report base.json --head-report head.json \
  --gate progressive --max-score 60 --format json --output changes.json
```

Repeat `--path` to select multiple roots. The default is the entire directory
and the default dialect is ANSI. Select source directories explicitly to keep
generated SQL and local environments out of the inventory. Capture writes
diagnostics and exits 2 for files that failed analysis. Review the
[baseline and its provenance](change-snapshots.md) before replacing it.
Keep the reviewed artifact separate from candidate output.

Report mode needs no Git, templating, network or warehouse. It also reads
legacy report schema 1.1. Supply `--base-root /old/repo --head-root /new/repo`
for absolute paths in legacy files. Roots map paths only. Missing provenance
or partial coverage prevents a strict pass. Recapture both revisions for
enforcement after changing the tool, parser, policy or metric versions.

## CI

In a trusted checkout with both commits already present and the CLI installed,
use the following as a blocking shell step. Supply the two commit IDs from CI.

```sh
sqlfluff-complexity diff --base-ref "$BASE_SHA" --head-ref "$HEAD_SHA" \
  --path models --dialect postgres --gate progressive --max-score 60 \
  --format sarif --output complexity.sarif
```

Preserve the exit code when uploading artifacts. Omit both gate flags for
advisory review. Exit 0 means advisory completion or pass, 1 means policy
failure, and 2 means invalid input, operational failure or an indeterminate
gate. Missing evidence takes precedence over failure. See the
[policy examples](change-policy.md) for absolute and delta modes.

A progressive budget of 60 allows 85 to fall to 72. It rejects 85 rising to
86 even if another file improves by 20. Added files must meet the budget.
New or worsened findings can independently fail the gate. Deletions never
offset increases. Absence from a partial scan alone cannot prove deletion.

[Git mode](change-git.md) reads exact local commits into separate temporary directories with
their own configuration. It excludes uncommitted changes and never fetches
history or installs dependencies. Rename detection depends on Git similarity.
Use report mode for untrusted projects. Capture and Git use raw SQL by
default. Only enable `--trusted-templating` for trusted Jinja sources. Unknown
compile context prevents certification. No dbt project execution is required.

SQLFluff compares paired Git sources for structural changes such as a changed
join predicate with an unchanged score. Classification is limited to supported
SELECT, WITH and set queries. Templates, ambiguous scopes, unsupported edits
and resource limits can produce unknown events. Events do not establish
semantic equivalence or affect the score gate.

## Output for coding agents

Use `--format json` for deterministic schema 1.0. Read `comparison.coverage`
and `comparison.diagnostics` first, then inspect `comparison.files` for
paths, status, reasons, comparable signed deltas and grouped findings.
A null delta means no valid subtraction. Check `comparison.structural_events`
separately. A null `gate` means advisory mode. Otherwise retain all
`gate.decisions` including failures alongside uncertainty. SARIF 2.1.0
anchors actionable results to head files and stores comparison details in
run properties. Console is the default. No format includes source text.

## Python API

```python
from pathlib import Path

from sqlfluff_complexity.change import api

result = api.compare_reports(Path("base.json"), Path("head.json"))
gate = api.evaluate_gate(result, api.GatePolicy("progressive", 60))
print(gate.status.value)
```

The same module exposes `capture_snapshot`, `serialize_snapshot`,
`load_snapshot` and `compare_snapshots` for in-memory use. For Git call
`api.compare_refs(Path.cwd(), ("HEAD~1", "HEAD"), dialect="postgres")`.
Both comparison entry points return a typed `ComparisonResult`.
