"""Local committed-tree analysis without touching the caller's working tree."""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from sqlfluff_complexity.change import git

if TYPE_CHECKING:
    from pathlib import Path


def run_git(repo: Path, *args: str) -> bytes:
    return subprocess.run(  # noqa: S603
        [  # noqa: S607
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=example@example.org",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            "-c",
            "core.hooksPath=/dev/null",
            *args,
        ],
        check=True,
        capture_output=True,
        cwd=repo,
        timeout=30,
        env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
    ).stdout


def commit_all(repo: Path) -> None:
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-m", "fixture")


@pytest.fixture(name="repo")
def fixture_repo(tmp_path: Path) -> Path:
    run_git(tmp_path, "init")
    models = tmp_path / "models"
    models.mkdir()
    (models / "old name.sql").write_text("SELECT 1")
    (models / "gone.sql").write_text("SELECT 2")
    (models / "kept.sql").write_text("SELECT * FROM a JOIN b ON a.key=b.key")
    (tmp_path / "unrelated.sql").write_text("SELECT 3")
    commit_all(tmp_path)
    run_git(tmp_path, "tag", "start")
    (models / "old name.sql").rename(models / "new\tname\n.SQL")
    (models / "gone.sql").unlink()
    (models / "added.sql").write_text("SELECT 4")
    (models / "kept.sql").write_text("SELECT * FROM a JOIN b ON a.id=b.id")
    (models / ".sqlfluff").write_text("[sqlfluff:rules:CPX_C201]\nmax_complexity_score = 1\n")
    commit_all(tmp_path)
    return tmp_path


def test_inventory(repo: Path) -> None:
    dirty = repo / "models" / "added.sql"
    dirty.write_text("SELECT 5")
    run_git(repo, "add", "-A")
    dirty.write_text("SELECT 6")
    index = run_git(repo, "ls-files", "--stage")
    result = git.analyze_refs(repo, "start", "HEAD", dialect="ansi", paths=("models",), include_sources=True)
    assert result.base.roots == ("models",)
    assert result.head.completeness == "full"
    assert result.added == ("models/added.sql",)
    assert result.deleted == ("models/gone.sql",)
    assert result.renames == {"models/old name.sql": "models/new\tname\n.SQL"}
    assert "unrelated.sql" not in result.base.entries
    kept = "models/kept.sql"
    assert result.base.entries[kept].policy_digest != result.head.entries[kept].policy_digest
    assert result.head.entries[kept].findings
    assert result.diagnostics
    assert list(result.sources) == [kept]
    assert result.sources[kept][1].endswith("a.id=b.id")
    assert dirty.read_text() == "SELECT 6"
    assert index == run_git(repo, "ls-files", "--stage")


def test_case_rename(repo: Path) -> None:
    run_git(repo, "mv", "unrelated.sql", "stage.sql")
    run_git(repo, "mv", "stage.sql", "Unrelated.sql")
    commit_all(repo)
    result = git.analyze_refs(repo, "HEAD~1", "HEAD", dialect="ansi")
    assert result.renames == {"unrelated.sql": "Unrelated.sql"}
    assert not result.sources


def test_symlink(repo: Path) -> None:
    (repo / "link.sql").symlink_to("../external.sql")
    commit_all(repo)
    with pytest.raises(ValueError, match="symlinks"):
        git.analyze_refs(repo, "start", "HEAD", dialect="ansi")


@pytest.mark.parametrize("ref", ["--help", "invalid\nref", "missing", "HEAD:models"])
def test_bad_ref(repo: Path, ref: str) -> None:
    with pytest.raises(ValueError, match=r"Invalid commit ref|Git failed"):
        git.analyze_refs(repo, ref, "HEAD", dialect="ansi")


def test_cleanup(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths: list[Path] = []

    def fail(path: Path, **_kwargs: object) -> None:
        paths.append(path)
        raise ValueError("Analyzer failed")

    monkeypatch.setattr(git, "capture_snapshot", fail)
    with pytest.raises(ValueError, match="Analyzer failed"):
        git.analyze_refs(repo, "start", "HEAD", dialect="ansi")
    assert paths
    assert not paths[0].exists()


@pytest.mark.parametrize("error", [FileNotFoundError(), subprocess.TimeoutExpired("git", 60)])
def test_git_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def fail(*_args: object, **_kwargs: object) -> None:
        raise error

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(ValueError, match="Git"):
        git.analyze_refs(tmp_path, "start", "HEAD", dialect="ansi")
