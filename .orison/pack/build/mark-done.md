# Mark the slice done

The slice landed on upstream, and `sync` brought upstream's branch into the project and found the landed commit on it. You record that it's done. That starts each slice waiting on this one, and Ship once this was the ask's last slice.

## The slice

{{goal}}

## What you do

The run's work folder is `.orison-work/<run>/`, where `<run>` is the run's id from `"$ORISON_PHASE_TOOL" run`. `land` wrote the landed commit's id there, in `landed`.

1. Add a note to the slice, `"$ORISON_PHASE_TOOL" note -`: the landed commit, what changed, and how it was checked. Take the verdicts from `check-results.md`, `try-it-results.md` and `review-findings.md` in the work folder. When the slice holds a `Left open:` note, say in a line that the question it names is still the person's, so it isn't lost under the note that says the slice is done. Build adds that note during this run, so read the slice's notes with `"$ORISON_PHASE_TOOL" read task-<slice>`, not from your goal. Keep it to a few lines.
2. When `review-findings.md` leaves a finding for a later slice, add it to that slice as a note too, `"$ORISON_PHASE_TOOL" note --task <slice> -`, saying which slice's review found it, so that slice's build sees it.
3. Set the slice `done`: `"$ORISON_PHASE_TOOL" status done`.

Read each write's answer with `"$ORISON_PHASE_TOOL" result <id>`. A status refused `already-made` was set by an earlier attempt. Change nothing else in your working copy.

## Reaching the engine

The agent state tool, the one the Finishing section below names, is your one way to the task, its runs and the ledger: read with its reads, and record what you do with its writes. Work an earlier phase sealed comes back to you through those reads and the inputs your phase declares. Never read or write the engine's own files or refs to get at any of it. Of the engine's refs and settings, you may read `refs/orison/base` in your working copy, `refs/orison/upstream/<branch>` and `refs/orison/runs/<session>/<run>` in the project, and the working copy's `orison.project` setting, and you write none of them. Finish with its `done` and `handoff` as this prompt says, never by writing their files. Orison's boundary map, `docs/engine/current/boundaries.md` in Orison's own repository, gives these contracts under § A running phase, § The project repository, § The ledger, § The evidence store and § Adapter input and output.
