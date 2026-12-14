# Complexity gates

Use two snapshots captured with the same selection, tool, parser, dialect,
compile context and effective policy. A complete selection can be a subset of
the repository. A passing gate covers only the declared roots.

Start with a nonblocking diff. To block newly introduced debt while allowing
existing models to improve gradually, use progressive mode.

```sh
sqlfluff-complexity diff --base-report base.json --head-report head.json
sqlfluff-complexity diff --base-report base.json --head-report head.json \
  --gate progressive --max-score 60
```

Each file is evaluated independently. An improvement in one file cannot
offset a regression elsewhere. All three strict modes require new files to
meet the absolute budget. A known deletion adds no regression.

| Mode        | Matched file limit                   | 85 → 72 | 85 → 86 | 55 → 61 |
| ----------- | ------------------------------------ | ------- | ------- | ------- |
| Absolute    | Budget                               | Fail    | Fail    | Fail    |
| Progressive | Greater of budget and previous value | Pass    | Fail    | Fail    |
| Delta       | Previous value plus allowance        | Pass    | Pass    | Fail    |

The examples use a budget of 60, a delta allowance of 5 and no independent
finding or metric regressions. To allow that increase on matched files, use

```sh
sqlfluff-complexity diff --base-report base.json --head-report head.json \
  --gate delta --max-score 60 --max-delta 5
```

## Independent checks

Strict modes reject new or worsened findings even if the score improves.
A group with increased multiplicity has a known new finding. If repeated
findings cannot be paired to rule out worsening, the result is indeterminate.
The report tracks file rollups, so its scope may differ from native lint.

In Python, pass a `GatePolicy` to `evaluate_gate(comparison, policy)`. Metric
limits use the same mode and delta allowance as the score. All limits must
be non-negative integers. Set `enforce_findings=False` only if score and
configured metric limits alone should decide regressions.

```python
from sqlfluff_complexity.change.contracts import GatePolicy
from sqlfluff_complexity.change.gate import evaluate_gate

policy = GatePolicy("progressive", budget=60, metric_budgets={"joins": 8})
result = evaluate_gate(comparison, policy)
```

## CI outcomes

- Exit 0 means a successful advisory run or a passing gate.
- Exit 1 means at least one policy failure with complete evidence.
- Exit 2 means invalid input, an operational error or an indeterminate
  strict gate. Examples include empty or partial inventories, missing
  measurements, parse errors, incompatible policy or legacy reports
  without provenance. Recapture comparable snapshots before enforcing.

Missing evidence takes precedence over a known violation. Inspect the
per-file decisions for both failure and uncertainty reasons.
