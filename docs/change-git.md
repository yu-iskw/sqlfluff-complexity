# Local Git comparison

`analyze_refs(Path.cwd(), "origin/main", "HEAD", dialect="ansi", paths=("models",))`
in `sqlfluff_complexity.change.git` compares exactly two local commits. Supply a
merge-base explicitly when needed. HEAD excludes uncommitted and staged edits.
Missing history in a shallow or partial clone is an error. Prepare both revisions
before invoking the tool.

Git reports renames using its similarity heuristic. A rewrite without a detected
rename appears as separate deletion and addition. Selected SQL files are scanned
in full on each side, including unchanged files. A rename crossing a selected
boundary appears as an addition or deletion within that selection. Coverage
says nothing about other roots or downstream macro users.

The adapter reads tree objects and materializes regular SQL and SQLFluff config
blobs in separate temporary directories. It never checks out, stashes, stages,
fetches or installs packages. It bypasses checkout filters, disables external
diffs and rejects selected symlinks, submodules, ambiguous paths and case or
Unicode collisions. Repository paths must use UTF-8 POSIX names. Spaces, tabs
and newlines are preserved. Optional `include_sources=True` returns changed
source pairs in memory. Treat those strings as sensitive.

Use trusted repositories, Git installations and Python environments. Temporary
directories provide isolation from working-tree edits, **not a sandbox**.
Raw SQL is the default. Explicit `trusted_templating=True` permits built-in
Jinja with unknown comparability. Custom templater settings, dbt and external
macro compilation require pre-generated reports. See
[reviewed baselines](change-snapshots.md) for details.
