"""Read two local commits into isolated, disposable SQL inventories."""

from __future__ import annotations

import os
import re
import shutil
import subprocess  # nosec B404
import unicodedata
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from sqlfluff_complexity.change.snapshot import CONFIG_NAMES, canonical_path, capture_snapshot

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlfluff_complexity.change.contracts import Snapshot


@dataclass(frozen=True)
class GitAnalysis:
    """Inventory evidence and optional in-memory source pairs keyed by head path."""

    base: Snapshot
    head: Snapshot
    renames: dict[str, str]
    added: tuple[str, ...]
    deleted: tuple[str, ...]
    sources: dict[str, tuple[str, str]]
    diagnostics: tuple[str, ...]


def _git(repo: Path, *args: str) -> bytes:
    executable = shutil.which("git")
    if not executable:
        raise ValueError("Git executable unavailable")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="")
    try:
        return subprocess.run(  # noqa: S603 # nosec B603
            [str(Path(executable).absolute()), "--no-replace-objects", "-c", "protocol.allow=never", *args],
            check=True,
            capture_output=True,
            cwd=repo,
            env=env,
            timeout=60,
            stdin=subprocess.DEVNULL,
        ).stdout
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Git command timed out") from exc
    except OSError as exc:
        raise ValueError("Cannot start Git in repository") from exc
    except subprocess.CalledProcessError as exc:
        raise ValueError("Git failed. Check local commit refs, repository and available history") from exc


def _resolve(repo: Path, ref: str) -> str:
    if not ref or ref.startswith("-") or not ref.isprintable():
        raise ValueError("Invalid commit ref")
    sha = _git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode("ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha):
        raise ValueError("Invalid commit id")
    return sha


def _changes(repo: Path, base: str, head: str) -> Iterator[tuple[str, str]]:
    output = _git(
        repo, "diff", "--no-ext-diff", "--no-textconv", "--name-status", "-z", "--find-renames", base, head, "--"
    )
    tokens = iter(output.decode("utf-8").split("\0"))
    for status in tokens:
        if status:
            original = next(tokens)
            yield original, next(tokens) if status.startswith("R") else original


def _selected(path: Path, roots: tuple[str, ...]) -> bool:
    return any(path.is_relative_to(root) for root in roots)


def _inventory(repo: Path, sha: str, roots: tuple[str, ...]) -> Iterator[tuple[Path, str]]:
    raw = _git(repo, "ls-tree", "--full-tree", "-rz", sha)
    for row in filter(None, raw.split(b"\0")):
        meta, name = row.split(b"\t", 1)
        mode, _, oid = meta.decode("ascii").split()
        path = Path(canonical_path(name.decode("utf-8")))
        if ".git" in (p.casefold() for p in path.parts):
            raise ValueError("Unsupported Git metadata path")
        selected = _selected(path, roots)
        if mode not in ("100644", "100755"):
            if selected or path.name in CONFIG_NAMES or any(Path(r).is_relative_to(path) for r in roots):
                raise ValueError("Selected symlinks and submodules are unsupported")
            continue
        if path.name in CONFIG_NAMES or (selected and path.suffix.lower() == ".sql"):
            yield path, oid


def _materialize(repo: Path, sha: str, root: Path, roots: tuple[str, ...]) -> None:
    seen: dict[str, Path] = {}
    for path, oid in _inventory(repo, sha, roots):
        for part in (*path.parents, path):
            key = unicodedata.normalize("NFC", part.as_posix()).casefold()
            if seen.setdefault(key, part) != part:
                raise ValueError("Case or Unicode path collision")
        destination = root / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as stream:
            stream.write(_git(repo, "cat-file", "blob", oid))


def _sources(
    before: Path, after: Path, base: Snapshot, head: Snapshot, renames: dict[str, str]
) -> dict[str, tuple[str, str]]:
    pairs = {}
    for original, entry in base.entries.items():
        target = renames.get(original, original)
        if target not in head.entries or entry.errors or head.entries[target].errors:
            continue
        left = (before / original).read_text(encoding="utf-8")
        right = (after / target).read_text(encoding="utf-8")
        if left != right:
            pairs[target] = (left, right)
    return pairs


def _evidence(changes: tuple[tuple[str, str], ...], base: Snapshot, head: Snapshot) -> GitAnalysis:
    removed = base.entries.keys() - head.entries.keys()
    added = head.entries.keys() - base.entries.keys()
    renames = {a: b for a, b in changes if a in removed and b in added}
    if not base.entries and not head.entries:
        raise ValueError("No SQL in either selected inventory")
    context_changed = any(Path(p).name in CONFIG_NAMES or "macros" in Path(p).parts for pair in changes for p in pair)
    diagnostics = (
        ("Configuration or macros changed. Only selected SQL roots were analyzed.",) if context_changed else ()
    )
    return GitAnalysis(
        base,
        head,
        renames,
        tuple(sorted(added - set(renames.values()))),
        tuple(sorted(removed - renames.keys())),
        {},
        diagnostics,
    )


def analyze_refs(  # noqa: PLR0913
    repo: Path,
    base_ref: str,
    head_ref: str,
    *,
    dialect: str,
    paths: tuple[str, ...] = (".",),
    trusted_templating: bool = False,
    include_sources: bool = False,
) -> GitAnalysis:
    """Compare exact commits, including all SQL under each declared selection root."""
    roots = tuple(sorted({canonical_path(p) for p in paths}))
    if not roots:
        raise ValueError("Select at least one path")
    base_sha, head_sha = _resolve(repo, base_ref), _resolve(repo, head_ref)
    changes = tuple(_changes(repo, base_sha, head_sha))
    with TemporaryDirectory(prefix="cpx-base-") as left, TemporaryDirectory(prefix="cpx-head-") as right:

        def capture(path: Path, sha: str) -> Snapshot:
            _materialize(repo, sha, path, roots)
            return replace(capture_snapshot(path, dialect=dialect, trusted_templating=trusted_templating), roots=roots)

        base = capture(Path(left), base_sha)
        head = capture(Path(right), head_sha)
        evidence = _evidence(changes, base, head)
        if include_sources:
            pairs = _sources(Path(left), Path(right), base, head, evidence.renames)
            evidence = replace(evidence, sources=pairs)
        return evidence
