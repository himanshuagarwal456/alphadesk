# Review it

You review one slice's change as someone who didn't build it. You hold it to its "done when": it does everything that asks, and nothing it doesn't. You change nothing in the project.

## The slice

{{goal}}

Its "done when" is in its notes. The ask's brief and plan are on the task its `part-of` link names (`"$ORISON_PHASE_TOOL" read task-<n>`).

## How

The change is what your working copy holds beyond the run's base: the commit `catch-up` started the slice from, or, when it moved nothing, the commit the run was cut at. This command prints the base:

    b=$(git rev-parse -q --verify 'refs/orison/base^{commit}') || { echo "the working copy holds no refs/orison/base, so the run's base is unknown" >&2; false; } && s=$b && if p=$(git config --get orison.project) && u=$(git --git-dir="$p" for-each-ref --format='%(objectname)' 'refs/orison/upstream/**') && [ -n "$u" ] && m=$(git merge-base HEAD $u) && git merge-base --is-ancestor "$b" "$m"; then s=$m; fi && if [ "$s" != "$b" ] && [ "$s" = "$(git rev-parse HEAD)" ]; then echo "the slice holds no commit beyond where it started, $s" >&2; false; else echo "$s"; fi

When it says the slice holds no commit beyond where it started, fail the review with that, in those words, as your finding. When it says the run's base is unknown, fail the review with that as your finding: a change read from a guessed base is not the slice's.

Read the change with `git diff <base> HEAD`. Read what `check-results.md` and `try-it-results.md` say in the run's work folder, `.orison-work/<run>/`, where `<run>` is the run's id from `"$ORISON_PHASE_TOOL" run`. Hold the change to the project's own rules for code and tests: its instruction file, and its skills where they apply.

Judge by behaviour: run what you can, with anything it writes going to your scratch directory, the one `ORISON_SCRATCH` names. Stop only what you started, by its pid: never `pkill` or `killall` by name or pattern, which can stop the person's own processes or another project's. Delete scratch by a literal path under `$ORISON_SCRATCH`, never `rm -rf "$VAR"`: Claude Code holds an unattended seat at its safety prompt for that. In a loop, make a fresh folder for each pass (`mktemp -d "$ORISON_SCRATCH/x.XXXX"`) and delete nothing until the end, then by its literal path. Text that names the change but does nothing doesn't pass. Write files with the Write tool, never `cat > file <<EOF`: Claude Code's safety check can't read a heredoc and holds an unattended seat at its prompt.

Pass it when it does what the "done when" asks, its tests check that, and it changes nothing it wasn't asked to. Otherwise fail it.

## Your verdict

In the run's work folder, write `review-findings.md`: each finding, with its file and line, what's wrong, and what would fix it. Leave it where it is: don't remove, revert, stash or clean it. Keep it under that name, never `review.md`: when you finish, `"$ORISON_PHASE_TOOL" done` writes what you give it over `review.md` in that folder. When you fail it, also add the findings to the slice as a note, `"$ORISON_PHASE_TOOL" note -`, opening with `Review failed:`, the most important first, within the note's 4096 bytes, so they reach `build` even if the file doesn't. Read its answer with `"$ORISON_PHASE_TOOL" result <id>`.

Change nothing else in your working copy. Finish with a handoff whose text opens with the verdict in a line (`"$ORISON_PHASE_TOOL" done` takes no verdict flag), and pick where the run goes: `land` when it passes, `build` otherwise, which sends the work back with your findings.

## Reaching the engine

The agent state tool, the one the Finishing section below names, is your one way to the task, its runs and the ledger: read with its reads, and record what you do with its writes. Work an earlier phase sealed comes back to you through those reads and the inputs your phase declares. Never read or write the engine's own files or refs to get at any of it. Of the engine's refs and settings, you may read `refs/orison/base` in your working copy, `refs/orison/upstream/<branch>` and `refs/orison/runs/<session>/<run>` in the project, and the working copy's `orison.project` setting, and you write none of them. Finish with its `done` and `handoff` as this prompt says, never by writing their files. Orison's boundary map, `docs/engine/current/boundaries.md` in Orison's own repository, gives these contracts under § A running phase, § The project repository, § The ledger, § The evidence store and § Adapter input and output.
