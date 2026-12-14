"""Bounded comparison of raw SQLFluff SELECT trees, without template execution.

The supported intersection is exercised on BigQuery, Postgres and Snowflake.
Other SQLFluff dialects are best effort. Compare named CTEs inside their own
parent and positional SELECTs only when their alignment is unambiguous. An
event describes observed syntax, never equivalence, impact or correctness.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from typing import TYPE_CHECKING

from sqlfluff.core import FluffConfig
from sqlfluff.core.parser import Lexer, Parser

from sqlfluff_complexity.change.contracts import ChangeEvent

if TYPE_CHECKING:
    from sqlfluff.core.parser.segments.base import BaseSegment

_MAX_LENGTH = 250_000
_MAX_DEPTH = 100
_UNKNOWN = "unknown_structural_change"
_KINDS = {
    "select_clause": "projection_changed",
    "where_clause": "filter_changed",
    "having_clause": "filter_changed",
    "groupby_clause": "group_by_changed",
    "case_expression": "case_changed",
    "set_operator": "set_operation_changed",
    "over_clause": "window_changed",
    "named_window": "window_changed",
    "join_type": "join_type_changed",
    "join_predicate": "join_predicate_changed",
}


class _UnsupportedError(ValueError):
    """We cannot reliably describe this edit."""


@dataclass
class _Evidence:
    node: BaseSegment
    signature: tuple[object, ...]


@dataclass
class _Scope:
    """One statement, CTE body or nested query."""

    clauses: dict[str, list[_Evidence]] = field(default_factory=dict)
    queries: list[_Scope] = field(default_factory=list)
    ctes: dict[str, _Scope] = field(default_factory=dict)
    aliases: set[str] = field(default_factory=set)
    residual: tuple[object, ...] = ()
    node: BaseSegment | None = None

    def add(self, key: str, node: BaseSegment, signature: tuple[object, ...]) -> None:
        self.clauses.setdefault(key, []).append(_Evidence(node, signature))


def _location(node: BaseSegment | None) -> tuple[int, int] | None:
    if node is not None and node.pos_marker:
        return node.pos_marker.source_position()
    return None


def _unknown(reason: str, scope: str = "file") -> ChangeEvent:
    return ChangeEvent(_UNKNOWN, scope, None, None, "unknown", reason)


def _parse(sql: str, config: FluffConfig) -> BaseSegment:
    if len(sql) > _MAX_LENGTH:
        raise _UnsupportedError("Source exceeds classification limit")
    if any(marker in sql for marker in ("{{", "{%", "{#", "/*+", "/*!", "sqlfluff:")):
        raise _UnsupportedError("Template, hint or inline configuration")
    tokens, errors = Lexer(config=config).lex(sql)
    root = Parser(config=config).parse(tokens) if not errors else None
    if not root or next(root.recursive_crawl("unparsable"), None):
        raise _UnsupportedError("SQLFluff could not parse source")
    return root


def _collect_cte(node: BaseSegment, scope: _Scope, depth: int) -> None:
    name = node.get_child("identifier")
    if not name:
        raise _UnsupportedError("Missing CTE name")
    # Keep exact spelling as identity. Reject ambiguous case variants conservatively.
    if name.raw.casefold() in scope.aliases:
        raise _UnsupportedError("Ambiguous CTE names")
    scope.aliases.add(name.raw.casefold())
    child = _Scope(node=node)
    scope.ctes[name.raw] = child
    child.residual = _children(node, child, depth)


def _join(node: BaseSegment, scope: _Scope, depth: int) -> tuple[object, ...]:
    target = node.get_child("from_expression_element")
    if not target:
        raise _UnsupportedError("Unsupported JOIN syntax")
    parts = [item for item in node.segments if item.is_code]
    pivot = parts.index(target)
    signature = [_visit(item, scope, depth + 1) for item in parts]
    scope.add("join_type", node, tuple(signature[:pivot]))
    if pivot + 1 < len(parts):
        scope.add("join_predicate", parts[pivot + 1], tuple(signature[pivot + 1 :]))
    return ("join", signature[pivot])


def _token(node: BaseSegment) -> tuple[str, str]:
    return node.get_type(), node.raw_upper if node.is_type("keyword") else node.raw


def _children(node: BaseSegment, scope: _Scope, depth: int) -> tuple[object, ...]:
    if depth > _MAX_DEPTH:
        raise _UnsupportedError("Tree exceeds classification depth")
    return tuple(part for child in node.segments if child.is_code and (part := _visit(child, scope, depth + 1)))


def _visit(node: BaseSegment, scope: _Scope, depth: int = 0) -> tuple[object, ...]:
    """Extract features once, replacing inner queries with opaque scope boundaries."""
    if not node.segments:
        return _token(node)
    if node.is_type("common_table_expression"):
        _collect_cte(node, scope, depth)
        result = ()
    elif node.is_type("select_statement"):
        child = _Scope(node=node)
        scope.queries.append(child)
        child.residual = _children(node, child, depth)
        result = ("query",)
    elif node.is_type("join_clause"):
        result = _join(node, scope, depth)
    else:
        result = _clause(node, scope, depth)
    return result


def _clause(node: BaseSegment, scope: _Scope, depth: int) -> tuple[object, ...]:
    signature = _children(node, scope, depth)
    if node.type in _KINDS:
        scope.add(node.type, node, signature)
        return (node.type,) if node.is_type("case_expression", "over_clause") else ()
    if node.is_type("with_compound_statement"):
        # WITH and separators change with CTE inventory, independently of the body.
        body = tuple(item for item in signature if item not in (("keyword", "WITH"), ("comma", ",")))
        return body[0] if len(body) == 1 and isinstance(body[0], tuple) else body
    return node.get_type(), signature


def _changes(before: _Scope, after: _Scope, scope: str) -> list[ChangeEvent]:
    events = []
    for key, kind in _KINDS.items():
        left, right = before.clauses.get(key, []), after.clauses.get(key, [])
        if [v.signature for v in left] == [v.signature for v in right]:
            continue
        if max(len(left), len(right)) > 1:
            events.append(_unknown(f"Ambiguous repeated {key}", scope))
            continue
        events.append(
            ChangeEvent(
                kind,
                scope,
                _location(left[0].node if left else None),
                _location(right[0].node if right else None),
                "high",
                f"Changed {key}",
            )
        )
    return events


def _compare(before: _Scope, after: _Scope, scope: str) -> list[ChangeEvent]:
    events = _changes(before, after, scope)
    if before.residual != after.residual:
        events.append(_unknown("Unsupported surrounding syntax changed", scope))
    for name in sorted(before.ctes.keys() | after.ctes.keys()):
        anchor = sha256(name.encode()).hexdigest()[:16]
        path = f"{scope}/cte:{anchor}"
        left, right = before.ctes.get(name), after.ctes.get(name)
        if left and right:
            events.extend(_compare(left, right, path))
        else:
            events.append(
                ChangeEvent(
                    "cte_added" if right else "cte_removed",
                    path,
                    _location(left.node if left else None),
                    _location(right.node if right else None),
                    "high",
                    "Named CTE inventory changed",
                )
            )
    events.extend(_pairs(before.queries, after.queries, f"{scope}/select"))
    return events


def _pairs(before: list[_Scope], after: list[_Scope], label: str) -> list[ChangeEvent]:
    if len(before) != len(after):
        return [_unknown("Query count changed", label)]
    changed = [
        edits
        for i, (left, right) in enumerate(zip(before, after, strict=True), 1)
        if (edits := _compare(left, right, f"{label}:{i}"))
    ]
    if len(changed) > 1:
        return [_unknown("Ambiguous positional alignment", label)]
    return changed[0] if changed else []


def _statements(root: BaseSegment) -> list[_Scope]:
    result = []
    for statement in root.get_children("statement"):
        if not statement.get_child("select_statement", "set_expression", "with_compound_statement"):
            raise _UnsupportedError("Unsupported statement")
        scope = _Scope(node=statement)
        scope.residual = _children(statement, scope, 0)
        result.append(scope)
    if not result:
        raise _UnsupportedError("No SELECT statements")
    return result


def _classify(before: BaseSegment, after: BaseSegment) -> tuple[ChangeEvent, ...]:
    events = _pairs(_statements(before), _statements(after), "statement")
    if events or before.raw == after.raw:
        return tuple(events)
    left = [_token(token) for token in before.raw_segments if token.is_code]
    right = [_token(token) for token in after.raw_segments if token.is_code]
    if left != right:
        return (_unknown("Unclassified token change"),)
    return (ChangeEvent("formatting_only", "file", None, None, "high", "Only trivia or keyword case changed"),)


def classify_changes(
    before_sql: str,
    after_sql: str,
    *,
    dialect: str,
    after_dialect: str | None = None,
    templated: bool = False,
) -> tuple[ChangeEvent, ...]:
    """Classify paired SELECT sources; set templated for unreliable source mapping.

    Uses only SQLFluff's lexer/parser, without rendering or executing SQL. Unknown
    covers parse failures, uncertain alignment and unsupported changes. Empty
    means no supported edit detected. Evidence locations are 1-based source positions.
    """
    if templated or after_dialect not in (None, dialect):
        return (_unknown("Uncertain source mapping or changed dialect"),)
    try:
        config = FluffConfig(overrides={"dialect": dialect, "templater": "raw"}, ignore_local_config=True)
        return _classify(_parse(before_sql, config), _parse(after_sql, config))
    except _UnsupportedError as exc:
        reason = str(exc)
    except (ValueError, KeyError, RecursionError, AssertionError):
        reason = "SQLFluff could not process this dialect or source"
    return (_unknown(reason),)
