#!/bin/sh
# The `sync` phase, after `land` put the slice onto upstream: it brings upstream's branch as it
# stands now, the person's own commits included, into the project as
# `refs/orison/upstream/<branch>`, and passes only once that branch holds the commit `land` wrote
# in `landed`: `mark-done`, after it, starts the slices that wait on this one, and their
# `catch-up` starts them from that ref. Upstream is named in the project's instruction file,
# CLAUDE.md or AGENTS.md at the root, on a line `Orison upstream: <absolute path or URL> <branch>`;
# it may be the project itself. The engine's upstream program, which ORISON_UPSTREAM names, does
# the fetch, and writes in the project only that ref and the objects it needs; no branch of the
# project's moves. A project and an upstream in different object formats share no commit, so
# nothing is fetched between them, and it fails saying so.
#
# It runs with no model, at `sandbox: none` so the person's repository and `gh` login are in
# reach, from the run's working copy, and writes nothing in it.
set -u
fail() {
	echo "sync: $*" >&2
	exit 1
}

# The run's work folder: the one folder under .orison-work, named as a run's, no link on the way.
folder() {
	[ ! -L "$1" ] || fail "$1 is a symbolic link"
	[ -d "$1" ] || fail "$1 is not a folder"
}
folder .orison-work
set -- .orison-work/*
[ $# -eq 1 ] || fail "the working copy holds no single run folder under .orison-work"
run=$1
set -f
case ${run#.orison-work/} in run-*[!0-9]* | run-) fail "$run is not a run's work folder" ;; run-*) ;; *) fail "$run is not a run's work folder" ;; esac
folder "$run"
# `land` writes the landed commit here: with none, nothing landed.
[ -f "$run/landed" ] && [ ! -L "$run/landed" ] || fail "$run/landed is missing: land wrote no landed commit"
landed=$(head -c 200 "$run/landed" | tr -d '[:space:]')
printf '%s' "$landed" | LC_ALL=C grep -Eqx '[0-9a-f]{40}([0-9a-f]{24})?' || fail "$run/landed holds '$landed', not a commit's id"

# Upstream, from the instruction file's line.
line=
for file in CLAUDE.md AGENTS.md; do
	[ -f "$file" ] && [ ! -L "$file" ] || continue
	line=$(grep -m 1 -E '^Orison upstream: ' "$file") && break
	line=
done
[ -n "$line" ] || fail "no line 'Orison upstream: <path or URL> <branch>' in CLAUDE.md or AGENTS.md"
set -- ${line#Orison upstream: }
[ $# -eq 2 ] || fail "'$line' names no path or URL and branch"
upstream=$1
branch=$2

# The engine's upstream program prints what it did, then the fetched commit last. A second try,
# for a `catch-up` that held the ref's lock at the same moment.
[ -n "${ORISON_UPSTREAM:-}" ] || fail "ORISON_UPSTREAM names no upstream program"
for try in 1 2; do
	said=$("$ORISON_UPSTREAM" fetch "$upstream" "$branch" --holds "$landed" 2>&1)
	fetched=$?
	[ $fetched -eq 1 ] && [ $try -eq 1 ] || break
done
last=$(printf '%s\n' "$said" | tail -n 1)
printf '%s\n' "$said" | sed '$d' >&2
case $fetched in
0) echo "sync: upstream's $branch is at $last in the project as refs/orison/upstream/$branch, and holds the landed commit $landed" ;;
2) fail "upstream's $branch at $last doesn't hold the landed commit $landed" ;;
*) fail "${last#upstream: }" ;;
esac
