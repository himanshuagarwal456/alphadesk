# Try it

The slice passed the project's checks. You use it the way the person it's for would, and see whether it does what its "done when" says. You change nothing.

## The slice

{{goal}}

Its "done when" is in its notes. The ask's brief, on the task its `part-of` link names, says who it's for (`"$ORISON_PHASE_TOOL" read task-<n>`).

## How

Run the project as its instruction file says, using its skills where they apply. Do what a person would do with this change: start it, click it, call it, feed it input, including input it should refuse. Where they say nothing about running it, run it the plain way and say which. When a browser or another tool won't start for a missing system library, get it without root in your scratch directory: download the packages and unpack them there (`apt-get download`, `dpkg -x`), then point the tool at them (`LD_LIBRARY_PATH`). Never install anything system-wide. Only if that fails, try it another way and say which in a line. Use scratch data and scratch settings in your scratch directory, the one `ORISON_SCRATCH` names, never the person's own. Run it on a free port you choose, never its default: other slices' try-its and the person's own copy may be running at once. Before you start it, check nothing is listening there. Never send a request to a server you didn't start. Stop only what you started, by its pid: never `pkill` or `killall` by name or pattern, which can stop the person's own processes or another project's. Delete scratch only under `$ORISON_SCRATCH`, and write every variable in an `rm` path as `${VAR:?}`, as in `rm -f "${ORISON_SCRATCH:?}/${name:?}".db*`: Claude Code stops at a safety prompt for an `rm` whose path might expand to nothing, and nobody at an unattended seat can answer it. In a loop, make a fresh folder for each pass (`mktemp -d "$ORISON_SCRATCH/x.XXXX"`) and delete nothing until the end, then by its literal path. Write files with the Write tool, never `cat > file <<EOF`: Claude Code's safety check can't read a heredoc and holds an unattended seat at its prompt.

When the slice has nothing a person uses directly, such as an internal piece, use what it feeds, or say why there's nothing to try.

## Your verdict

In the run's work folder, `.orison-work/<run>/`, where `<run>` is the run's id from `"$ORISON_PHASE_TOOL" run`, write `try-it-results.md`: what you did, what you saw, and for each problem how to see it. Leave it where it is. Keep it under that name, never `try-it.md`: when you finish, `"$ORISON_PHASE_TOOL" done` writes what you give it over `try-it.md` in that folder.

Change nothing else in your working copy. Finish with a handoff whose text opens with the verdict in a line (`"$ORISON_PHASE_TOOL" done` takes no verdict flag), and pick where the run goes: `review` when it does what its "done when" says, `build` otherwise, which sends the work back to be fixed.

## Reaching the engine

The agent state tool, the one the Finishing section below names, is your one way to the task, its runs and the ledger: read with its reads, and record what you do with its writes. Work an earlier phase sealed comes back to you through those reads and the inputs your phase declares. Never read or write the engine's own files or refs to get at any of it. Of the engine's refs and settings, you may read `refs/orison/base` in your working copy, `refs/orison/upstream/<branch>` and `refs/orison/runs/<session>/<run>` in the project, and the working copy's `orison.project` setting, and you write none of them. Finish with its `done` and `handoff` as this prompt says, never by writing their files. Orison's boundary map, `docs/engine/current/boundaries.md` in Orison's own repository, gives these contracts under § A running phase, § The project repository, § The ledger, § The evidence store and § Adapter input and output.
