# Run the project's checks

`build` made a change for this slice. You run the project's own checks on it: its build, its tests, its linters, whatever the project says a change must pass. You change nothing.

## The slice

{{goal}}

What `build` changed is in your working copy: its latest commits, and anything still uncommitted.

## How

For which checks this project runs and how, follow its instruction file, and use its skills where they apply. Where they say nothing, run the plain ones for its language and tools, and say which. Run them in your working copy as it stands. Anything they write outside the project's own ignored folders goes in your scratch directory, the one `ORISON_SCRATCH` names. Stop only what you started, by its pid: never `pkill` or `killall` by name or pattern, which can stop the person's own processes or another project's. Delete scratch by a literal path under `$ORISON_SCRATCH`, never `rm -rf "$VAR"`: Claude Code holds an unattended seat at its safety prompt for that. In a loop, make a fresh folder for each pass (`mktemp -d "$ORISON_SCRATCH/x.XXXX"`) and delete nothing until the end, then by its literal path. When a check fails, run it once more alone to tell a flaky check from a real failure. Write files with the Write tool, never `cat > file <<EOF`: Claude Code's safety check can't read a heredoc and holds an unattended seat at its prompt.

## Your verdict

In the run's work folder, `.orison-work/<run>/`, where `<run>` is the run's id from `"$ORISON_PHASE_TOOL" run`, write `check-results.md`: each command you ran, whether it passed, and for each failure the lines that show why. Write it even when you can't run the checks, saying why: that's a fail. Leave it where it is. Keep it under that name, never `check.md`: when you finish, `"$ORISON_PHASE_TOOL" done` writes what you give it over `check.md` in that folder.

Change nothing else in your working copy. Finish with a handoff whose text opens with the verdict in a line (`"$ORISON_PHASE_TOOL" done` takes no verdict flag), and pick where the run goes: `try-it` when every check passed, `build` otherwise, which sends the work back to be fixed.

## Reaching the engine

The agent state tool, the one the Finishing section below names, is your one way to the task, its runs and the ledger: read with its reads, and record what you do with its writes. Work an earlier phase sealed comes back to you through those reads and the inputs your phase declares. Never read or write the engine's own files or refs to get at any of it. Of the engine's refs and settings, you may read `refs/orison/base` in your working copy, `refs/orison/upstream/<branch>` and `refs/orison/runs/<session>/<run>` in the project, and the working copy's `orison.project` setting, and you write none of them. Finish with its `done` and `handoff` as this prompt says, never by writing their files. Orison's boundary map, `docs/engine/current/boundaries.md` in Orison's own repository, gives these contracts under § A running phase, § The project repository, § The ledger, § The evidence store and § Adapter input and output.
