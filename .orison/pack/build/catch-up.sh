#!/bin/sh
# The `catch-up` phase, before `build`: it brings upstream's branch as it stands now, the person's
# own latest commits included, into the project as `refs/orison/upstream/<branch>`, and moves this
# slice's working copy to it, so the slice starts from everything the person has committed, not
# from the project's branch as the run was cut from it. Upstream is named in the project's
# instruction file, CLAUDE.md or AGENTS.md at the root, on a line
# `Orison upstream: <absolute path or URL> <branch>`; it may be the project itself. The engine's
# upstream program, which ORISON_UPSTREAM names, does the fetch, and writes in the project only
# that ref and the objects it needs; no branch of the project's moves. A project and an upstream
# in different object formats share no commit, and nothing is fetched between them.
#
# It fast-forwards the run's work branch to the fetched commit only while the slice has no commits
# of its own and nothing uncommitted. It keeps no record of where the slice starts: `review` and
# `land` find it as the newest commit the working copy shares with the project's
# `refs/orison/upstream/` refs, which only the upstream program writes, and the engine's own
# `refs/orison/base` stays the commit it cut the run at. When the
# fetched commit doesn't descend from the run's base, as when the project's branch holds commits
# upstream doesn't, nothing moves and the slice starts from its base: `land` carries its change to
# upstream as a patch either way. It never stops the slice: when anything is missing or fails, it
# says so and the working copy stays where it is. It runs with no model, at `sandbox: none`, from
# the run's working copy, and writes nothing in its work folder.
set -u
export GIT_ATTR_NOSYSTEM=1 GIT_NO_REPLACE_OBJECTS=1 GIT_OPTIONAL_LOCKS=0
fail() {
	echo "catch-up: $*; the working copy stays where it is" >&2
	exit 0
}
# Git that runs no hook, monitor or signing program, and reads no attributes or ignore file of
# anyone's choosing: agent seats write the working copy's git directory.
g() {
	git -c core.hooksPath=/dev/null -c core.fsmonitor=false -c core.autocrlf=false -c commit.gpgSign=false \
		-c core.attributesFile=/dev/null -c core.excludesFile=/dev/null -c core.commitGraph=false "$@"
}

# Upstream, from the instruction file's line.
line=
for file in CLAUDE.md AGENTS.md; do
	[ -f "$file" ] && [ ! -L "$file" ] || continue
	line=$(grep -m 1 -E '^Orison upstream: ' "$file") && break
	line=
done
[ -n "$line" ] || fail "no line 'Orison upstream: <path or URL> <branch>' in CLAUDE.md or AGENTS.md"
set -f
set -- ${line#Orison upstream: }
[ $# -eq 2 ] || fail "'$line' names no path or URL and branch"
upstream=$1
branch=$2

# The engine's upstream program prints what it did, then the fetched commit last.
[ -n "${ORISON_UPSTREAM:-}" ] || fail "ORISON_UPSTREAM names no upstream program"
said=$("$ORISON_UPSTREAM" fetch "$upstream" "$branch" 2>&1)
fetched=$?
last=$(printf '%s\n' "$said" | tail -n 1)
if [ $fetched -ne 0 ]; then
	printf '%s\n' "$said" | sed '$d' >&2
	fail "${last#upstream: }"
fi
printf '%s\n' "$said" | sed '$d' | sed 's/^upstream: /catch-up: /'
theirs=$last

# The working copy, moved to upstream's commit by a fast-forward of its own work branch.
here=$(g rev-parse --verify --quiet "HEAD^{commit}") || fail "the working copy has no commit"
base=$(g rev-parse --verify --quiet "refs/orison/base^{commit}") || base=$here
if [ "$here" = "$theirs" ]; then
	echo "catch-up: the slice already starts from $theirs"
	exit 0
fi
if g merge-base --is-ancestor "$theirs" "$here"; then
	echo "catch-up: the working copy already holds upstream's $branch at $theirs; it stays where it is"
	exit 0
fi
if ! g merge-base --is-ancestor "$here" "$theirs"; then
	[ "$here" = "$base" ] || fail "the slice has commits of its own"
	fail "upstream's $branch at $theirs doesn't descend from the run's base $base"
fi
[ -z "$(g status --porcelain --untracked-files=no)" ] || fail "the working copy has uncommitted changes"
g merge --ff-only --quiet "$theirs" || fail "git could not fast-forward the working copy to $theirs"
echo "catch-up: the slice starts from $theirs, upstream's $branch as it stands"
