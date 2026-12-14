"""Source-pair fixtures for SQLFluff-only change classification."""

from pathlib import Path

import pytest

from sqlfluff_complexity.change.classify import classify_changes

_DIALECTS = ("postgres", "bigquery", "snowflake")
_UNKNOWN = "unknown_structural_change"
_CTE = "WITH q AS (SELECT 1) SELECT 2"


@pytest.mark.parametrize("dialect", _DIALECTS)
@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("SELECT a FROM t INNER JOIN b ON t.id=b.id", "SELECT a FROM t LEFT JOIN b ON t.id=b.id", "join_type_changed"),
        ("SELECT a FROM t JOIN b ON t.id=b.id", "SELECT a FROM t JOIN b ON t.k=b.k", "join_predicate_changed"),
        ("SELECT a FROM t JOIN b USING(id)", "SELECT a FROM t JOIN b USING(k)", "join_predicate_changed"),
        ("SELECT a FROM t", "SELECT a FROM t WHERE a > 0", "filter_changed"),
        ("SELECT a FROM t GROUP BY a HAVING a>2", "SELECT a FROM t GROUP BY a HAVING a>1", "filter_changed"),
        ("SELECT a FROM t GROUP BY a", "SELECT a FROM t GROUP BY a,b", "group_by_changed"),
        ("SELECT CASE WHEN a THEN 1 WHEN b THEN 2 END", "SELECT CASE WHEN b THEN 2 WHEN a THEN 1 END", "case_changed"),
        ("SELECT 1 UNION ALL SELECT 2", "SELECT 1 UNION DISTINCT SELECT 2", "set_operation_changed"),
        ("SELECT SUM(x) OVER (PARTITION BY a)", "SELECT SUM(x) OVER (PARTITION BY b)", "window_changed"),
        ("SELECT SUM(x) OVER (ORDER BY a)", "SELECT SUM(x) OVER (ORDER BY b)", "window_changed"),
        (
            "SELECT SUM(x) OVER (ORDER BY a ROWS 1 PRECEDING)",
            "SELECT SUM(x) OVER (ORDER BY a ROWS 2 PRECEDING)",
            "window_changed",
        ),
        ("SELECT 2", _CTE, "cte_added"),
        (_CTE, "SELECT 2", "cte_removed"),
        ("SELECT 'Secret'", "SELECT 'secret'", "projection_changed"),
        ("SELECT a-b", "SELECT b-a", "projection_changed"),
        ("SELECT a FROM t", "SELECT a FROM u", _UNKNOWN),
    ],
)
def test_edit_and_trivia(before: str, after: str, expected: str, dialect: str) -> None:
    """Every supported edit also has a comments/whitespace-only control."""
    events = classify_changes(before, after, dialect=dialect)
    assert [event.kind for event in events] == [expected]
    assert "secret" not in repr(events).lower()
    trivia = classify_changes(before, "-- comment\n" + before + "  ", dialect=dialect)
    assert [event.kind for event in trivia] == ["formatting_only"]


@pytest.mark.parametrize("dialect", _DIALECTS)
def test_identifier_case(dialect: str) -> None:
    quote = "`" if dialect == "bigquery" else '"'
    sql = f"SELECT {quote}MyCol{quote}"
    assert classify_changes(sql, sql.replace("MyCol", "mycol"), dialect=dialect)[0].kind == "projection_changed"


@pytest.mark.parametrize(
    "dialect", sorted(p.name for p in (Path(__file__).parents[1] / "fixtures/sql").iterdir() if p.is_dir())
)
def test_dialect_matrix(dialect: str) -> None:
    assert not classify_changes("SELECT 1", "SELECT 1", dialect=dialect)
    assert classify_changes("SELECT 1", "SELECT 2", dialect=dialect)[0].kind == "projection_changed"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT FROM",
        "UPDATE t SET a=1",
        "WITH q AS (SELECT 1), q AS (SELECT 2) SELECT * FROM q",
        "SELECT {{ secret }}",
        "SELECT 1; SELECT 2",
        "SELECT /*+ hint */ 1",
        "SELECT " + " " * 250_000 + "1",
        "SELECT " + "(" * 150 + "2" + ")" * 150,
    ],
)
def test_incomplete_or_ambiguous(sql: str) -> None:
    assert classify_changes("SELECT 1", sql, dialect="postgres")[0].kind == _UNKNOWN


def test_unreliable_mapping() -> None:
    assert classify_changes("SELECT 1", "SELECT 1", dialect="ansi", templated=True)[0].kind == _UNKNOWN
    assert classify_changes("SELECT 1", "SELECT 1", dialect="ansi", after_dialect="postgres")[0].kind == _UNKNOWN
    assert classify_changes("SELECT 1", "SELECT 1", dialect="bad-dialect")[0].kind == _UNKNOWN


def test_correlated_filter_locations() -> None:
    sql = "SELECT 1;\nSELECT * FROM t WHERE EXISTS (SELECT 1 FROM u\n WHERE u.a=t.a)"
    after = sql.replace("t.a", "t.b").replace(" WHERE u", "\n   WHERE u")
    (event,) = classify_changes(sql, after, dialect="postgres")
    assert event.kind == "filter_changed"
    assert event.scope == "statement:2/select:1/select:1"
    assert event.before_location == (3, 2)
    assert event.after_location == (4, 4)


def test_shadowed_cte_is_local() -> None:
    sql = "WITH q AS (SELECT 1), r AS (WITH q AS (SELECT 2) SELECT * FROM q) SELECT * FROM r"
    after = sql.replace("2", "3")
    (event,) = classify_changes(sql, after, dialect="postgres")
    assert event.kind == "projection_changed"
    assert event.scope.count("/cte:") == 2
    assert classify_changes(sql, after, dialect="postgres") == (event,)


def test_reordered_statements() -> None:
    events = classify_changes("SELECT 1; SELECT 2", "SELECT 2; SELECT 1", dialect="ansi")
    assert [event.kind for event in events] == [_UNKNOWN]
