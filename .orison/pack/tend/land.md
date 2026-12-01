# Land the next milestone

`review` looked back at the cycle, and the operator approved its proposal for the next milestone. You carry it out while you hold the board.

## The run

{{goal}}

## What you do

Read the approved proposal at `.orison-work/<run>/next.md`, where `<run>` is the run's id from `"$ORISON_PHASE_TOOL" run`. `review`'s summary is in `review.md` there. (The run reaches you straight from the operator's answer, so read these files, not a hand-on.) Then:

For the tool's options, run `"$ORISON_PHASE_TOOL" help`. Never put `--help` after a command such as `task new`: the tool takes it as the title and makes a task.

1. **Open the new milestone:** `"$ORISON_PHASE_TOOL" task new "<its title>" --note - --status open`, with its goals as the note.
2. **Close the old one,** when there is one: add the look back as a note on it (`"$ORISON_PHASE_TOOL" note --task <old> -`), and set it `closed` (`"$ORISON_PHASE_TOOL" status --task <old> closed`).
3. **Move carryovers in:** link each one to the new milestone, `"$ORISON_PHASE_TOOL" link add --task <n> orison:<new> in`.
4. **Promote the picked backlog:** link each to the new milestone the same way, then set it `asked` (`"$ORISON_PHASE_TOOL" status --task <n> asked`). Shape starts on each.
5. **File process changes:** each as a new ask, `"$ORISON_PHASE_TOOL" task new "<title>" --note - --link orison:<new> --word in --status asked`.

Each write prints an id: read its answer with `"$ORISON_PHASE_TOOL" result <id>`. Change nothing in your working copy. Finish with a handoff listing the new milestone's number and what moved.

## Reaching the engine

The agent state tool, the one the Finishing section below names, is your one way to the task, its runs and the ledger: read with its reads, and record what you do with its writes. Work an earlier phase sealed comes back to you through those reads and the inputs your phase declares. Never read or write the engine's own files or refs to get at any of it. Of the engine's refs and settings, you may read `refs/orison/base` in your working copy, `refs/orison/upstream/<branch>` and `refs/orison/runs/<session>/<run>` in the project, and the working copy's `orison.project` setting, and you write none of them. Orison's boundary map, `docs/engine/current/boundaries.md` in Orison's own repository, gives these contracts under § A running phase, § The project repository, § The ledger and § The evidence store.
