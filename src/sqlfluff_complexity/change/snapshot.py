"""Offline snapshot IO and opt-in capture using repository-local SQLFluff settings."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import asdict, fields
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any

import sqlfluff
from sqlfluff.core import FluffConfig
from sqlfluff.core.config.ini import load_ini_string
from sqlfluff.core.config.toml import load_toml_file_config
from sqlfluff.core.config.validate import validate_config_dict
from sqlfluff.core.helpers.dict import nested_combine

from sqlfluff_complexity import __version__
from sqlfluff_complexity.change.contracts import (
    FINGERPRINT_VERSION,
    METRIC_VERSION,
    SCHEMA_VERSION,
    Finding,
    Snapshot,
    SnapshotEntry,
)
from sqlfluff_complexity.report import analyze_with_policy, validate_cpx_plugin_config

if TYPE_CHECKING:
    from sqlfluff.core.types import ConfigMappingType

CONFIG_NAMES = ("setup.cfg", "tox.ini", "pep8.ini", ".sqlfluff", "pyproject.toml")


def _digest(*values: object) -> str:
    encoded = json.dumps(values, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _string(value: Any) -> str:
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("Expected nonempty string")
    return value


def _number(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("Expected nonnegative integer")
    return value


def _array(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    raise ValueError("Expected JSON array")


def _object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    raise ValueError("Expected JSON object")


def _unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("Duplicate JSON key")
    return result


def canonical_path(value: str, root: Path | None = None) -> str:
    """Map an absolute POSIX report path only under an explicit absolute root."""
    path = PurePosixPath(_string(value))
    if ".." in path.parts or "\\" in value or PureWindowsPath(value).drive:
        raise ValueError("Unsafe or ambiguous path")
    if path.is_absolute():
        if root is None or not root.is_absolute() or ".." in root.parts:
            raise ValueError("Absolute path requires an explicit absolute root")
        path = path.relative_to(root)
    return path.as_posix()


def _counters(raw: Any) -> dict[str, int] | None:
    if raw is None:
        return None
    return {_string(k): _number(v) for k, v in _object(raw).items()}


def _finding(item: dict[str, Any], legacy: bool) -> Finding:
    actual = item["score" if legacy else "actual"]
    if item.get("threshold") is not None:
        _number(item["threshold"])
    anchor = item.get("scope_anchor")
    return Finding(
        _string(item["rule_id"]),
        _string(item["metric"]),
        None if actual is None else _number(actual),
        None if anchor is None else _string(anchor),
        _string(item.get("scope_kind", "file")),
    )


def _observations(item: dict[str, Any], legacy: bool) -> tuple[Finding, ...]:
    raw = _array(item["findings_detail" if legacy else "findings"])
    return tuple(
        _finding(_object(f), legacy) for f in raw if _object(f).get("rule_id") != "CPX_PARSE_ERROR" or not legacy
    )


def _policy_fields(item: dict[str, Any]) -> dict[str, Any]:
    limits = item.get("thresholds")
    if limits is not None:
        limits = {_string(k): _string(v) if k == "mode" else _number(v) for k, v in _object(limits).items()}
    weights = _counters(item.get("weights"))
    templater = item.get("templater")
    digest = item.get("policy_digest")
    if digest is not None and (templater != "raw" or digest != _digest(templater, weights, limits)):
        raise ValueError("Inconsistent policy digest")
    return {
        "policy_digest": digest,
        "templater": None if templater is None else _string(templater),
        "thresholds": limits,
        "weights": weights,
    }


def _entry(item: dict[str, Any], legacy: bool, root: Path | None) -> SnapshotEntry:
    path = canonical_path(item["path"], root)
    if path == ".":
        raise ValueError("Missing file path")
    errors = tuple(_string(e) for e in _array(item["errors"]))
    metrics = _counters(item["metrics"])
    score = None if item["score"] is None else _number(item["score"])
    if errors and (score is not None or metrics is not None):
        raise ValueError("Error entries cannot have scores or metrics")
    if not errors and (score is None or not metrics):
        raise ValueError("Expected score and counters or errors")
    return SnapshotEntry(
        path, score, metrics, _observations(item, legacy), errors, **({} if legacy else _policy_fields(item))
    )


def _entries(raw: Any, legacy: bool, root: Path | None) -> dict[str, SnapshotEntry]:
    result = {}
    for item in _array(raw):
        entry = _entry(_object(item), legacy, root)
        if entry.path in result:
            raise ValueError("Duplicate file path")
        result[entry.path] = entry
    return result


def _modern(data: dict[str, Any], entries: dict[str, SnapshotEntry]) -> Snapshot:
    roots = tuple(canonical_path(p) for p in _array(data["roots"]))
    if data["completeness"] not in ("full", "partial") or (not roots and data["completeness"] == "full"):
        raise ValueError("Invalid snapshot coverage")
    if any(not any(Path(p).is_relative_to(r) for r in roots) for p in entries) and roots:
        raise ValueError("File outside selected roots")
    for name in ("tool_version", "metric_version", "fingerprint_version", "dialect", "sqlfluff_version"):
        if data[name] is not None:
            _string(data[name])
    if data["context_digest"] is not None and data["context_digest"] != _digest(
        _string(data["sqlfluff_version"]), _string(data["dialect"])
    ):
        raise ValueError("Inconsistent context digest")
    return Snapshot(
        SCHEMA_VERSION,
        data["tool_version"],
        data["metric_version"],
        data["fingerprint_version"],
        data["context_digest"],
        data["completeness"],
        entries,
        roots,
        data["sqlfluff_version"],
        data["dialect"],
        tuple(_string(d) for d in _array(data["diagnostics"])),
    )


def load_snapshot(path: Path | str, *, root: Path | None = None) -> Snapshot:
    """Read a versioned snapshot or full schema 1.1 report without executing SQL."""
    data = _object(json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique))
    try:
        if data["schema_version"] == "1.1" and data.get("tool") == "sqlfluff-complexity":
            return Snapshot(
                "1.1", _string(data["version"]), None, None, None, "partial", _entries(data["entries"], True, root)
            )
        if data["schema_version"] == SCHEMA_VERSION:
            return _modern(data, _entries(data["entries"], False, root))
        raise ValueError("Unsupported report or snapshot schema")
    except KeyError as exc:
        raise ValueError(f"Missing required field {exc}") from exc


def _entry_json(entry: SnapshotEntry) -> dict[str, Any]:
    result = {}
    for field in fields(entry):
        value = getattr(entry, field.name)
        result[field.name] = dict(value) if isinstance(value, Mapping) else value
    result["findings"] = [asdict(f) for f in entry.findings]
    return result


def serialize_snapshot(snapshot: Snapshot) -> str:
    """Write stable UTF-8 JSON. Legacy input is upgraded with unknown provenance."""
    data = {f.name: getattr(snapshot, f.name) for f in fields(snapshot)}
    data["schema_version"] = SCHEMA_VERSION
    data["entries"] = [_entry_json(e) for e in snapshot.entries.values()]
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _local_config(root: Path, relative: Path) -> ConfigMappingType:
    """Read only in-tree config files, avoiding SQLFluff's process-wide path cache."""
    settings: ConfigMappingType = {}
    for parent in reversed(relative.parents):
        for name in CONFIG_NAMES:
            path = root / parent / name
            if path.is_symlink():
                raise ValueError("Symlinked SQLFluff configuration")
            if path.is_file():
                config = (
                    load_toml_file_config(str(path))
                    if name == "pyproject.toml"
                    else load_ini_string(path.read_text(encoding="utf-8"))
                )
                validate_config_dict(config, str(path))
                settings = nested_combine(settings, config)
    return settings


def _configuration(settings: ConfigMappingType, dialect: str, trusted: bool) -> FluffConfig:
    core = _object(settings.get("core", {}))
    templater = core.get("templater", "jinja" if trusted else "raw")
    if templater != "raw" and not (trusted and templater == "jinja"):
        raise ValueError("Unsupported templater. Use trusted Jinja or pre-generated reports")
    if settings.get("templater") and templater != "raw":
        raise ValueError("Custom templater settings require pre-generated reports")
    config = FluffConfig(configs=settings, overrides={"dialect": dialect, "templater": templater})
    validate_cpx_plugin_config(config)
    return config


def _known_context(settings: ConfigMappingType, templater: str) -> bool:
    core = _object(settings.get("core", {}))
    return (
        templater == "raw"
        and set(core)
        <= {
            "dialect",
            "templater",
            "rules",
            "exclude_rules",
            "max_line_length",
            "processes",
        }
        and set(settings) <= {"core", "rules", "layout", "indentation", "templater"}
    )


def _capture_entry(root: Path, relative: Path, dialect: str, trusted: bool) -> SnapshotEntry:
    settings = _local_config(root, relative)
    config = _configuration(settings, dialect, trusted)
    templater = str(config.get("templater"))
    path = root / relative
    try:
        sql = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return SnapshotEntry(relative.as_posix(), None, None, errors=("Could not read SQL file",))
    if re.search(r"--\s*sqlfluff:", sql, re.IGNORECASE):
        raise ValueError("Inline SQLFluff configuration is unsupported")
    if templater == "raw" and any(marker in sql for marker in ("{{", "{%", "{#")):
        raise ValueError("Templated SQL requires trusted Jinja or pre-generated reports")
    result, policy, weights = analyze_with_policy(path, relative, config)
    limits = asdict(policy)
    findings = tuple(
        Finding(f.rule_id, f.metric, f.score, "file") for f in result.findings if f.rule_id != "CPX_PARSE_ERROR"
    )
    return SnapshotEntry(
        relative.as_posix(),
        result.score,
        result.metrics.to_report_counters() if result.metrics else None,
        findings,
        ("SQLFluff analysis failed",) if result.errors else (),
        _digest(templater, weights, limits) if _known_context(settings, templater) else None,
        templater,
        weights,
        limits,
    )


def _walk(path: Path) -> list[Path]:
    if path.is_symlink():
        raise ValueError("Symlinks are unsupported in snapshot inventories")
    if path.is_file():
        return [path] if path.suffix.lower() == ".sql" else []
    if not path.is_dir():
        raise ValueError("Missing selection root")
    return [sql for child in path.iterdir() if child.name != ".git" for sql in _walk(child)]


def capture_snapshot(
    root: Path, *, paths: tuple[str, ...] = (".",), dialect: str, trusted_templating: bool = False
) -> Snapshot:
    """Capture a declared complete SQL inventory, independent of process CWD."""
    roots = tuple(sorted({canonical_path(p) for p in paths}))
    if not roots:
        raise ValueError("Select at least one path")
    files: set[Path] = set()
    for name in roots:
        if any((root / p).is_symlink() for p in Path(name).parents):
            raise ValueError("Symlinked selection root")
        files.update(_walk(root / name))
    entries = {
        p.relative_to(root).as_posix(): _capture_entry(root, p.relative_to(root), dialect, trusted_templating)
        for p in sorted(files)
    }
    version = sqlfluff.__version__
    return Snapshot(
        SCHEMA_VERSION,
        __version__,
        METRIC_VERSION,
        FINGERPRINT_VERSION,
        _digest(version, dialect),
        "full",
        entries,
        roots,
        version,
        dialect,
    )
