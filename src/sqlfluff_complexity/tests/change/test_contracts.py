"""Contract invariants."""

from dataclasses import replace

import pytest

from sqlfluff_complexity.tests.change.contract_fixtures import entry, scenarios, snapshot


def test_missing_and_zero() -> None:
    cases = scenarios()
    assert cases["error"].entries["a.sql"].score is None
    assert cases["base"].entries["old.sql"].score == 0
    assert cases["legacy"].context_digest is None
    assert cases["partial"].completeness == "partial"
    assert len(cases["repeated"].entries["a.sql"].findings) == 2


def test_mapping_is_copied_and_sorted() -> None:
    metrics = {"joins": 1}
    model = replace(entry("z.sql", 1), metrics=metrics)
    metrics.clear()
    assert model.metrics == {"joins": 1}
    result = snapshot(model, entry("a.sql", 0))
    assert list(result.entries) == ["a.sql", "z.sql"]
    with pytest.raises(ValueError, match="key"):
        replace(result, entries={"other": model})
