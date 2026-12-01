# Fit the plan in

`plan` wrote a plan for this task. You file its slices and queue them. You hold the board while you work, so no other planning or grooming reorders the queue at the same time.

## The task

{{goal}}

## First

Read the task's status as it stands now: `"$ORISON_PHASE_TOOL" read task-<n>`, where `<n>` is the task's number. When it isn't `approved` any more, `plan` sent it back to Shape or dropped it. Then file nothing and finish.

Read the plan at `.orison-work/<run>/full-plan.md`, where `<run>` is the run's id from `"$ORISON_PHASE_TOOL" run`. `plan.md` there holds only `plan`'s summary. (The run can reach you straight from a card the operator answered, so read these files, not a hand-on.)

## File the slices

Before you file, check that every promise in the plan's approach and its calls made, such as a command-line option, a format or a limit, is in some slice's "done when" or note. Put each one that's missing into the slice that builds it.

For each slice, in the plan's order, make a task:

    "$ORISON_PHASE_TOOL" task new "<the slice's title>" --note - --link orison:<ask> --word part-of --link orison:<slice it needs> --word depends-on --status <ready or planned> < <file holding the slice's note>

For the tool's options, run `"$ORISON_PHASE_TOOL" help`. Never put `--help` after a command such as `task new`: the tool takes it as the title and makes a task.

- **The note** holds its "done when", how to check it, and `Risky: <why>` when the plan marked it risky. Add each call the plan made that this slice needs, in full: names, numbers, limits, formats and choices. Builders can't read the plan's file: it goes when this run ends. A note holds at most 4096 bytes.
- **`part-of`** points to the ask. For a normal plan the ask is this task. For a fix folded into another ask, it's that ask.
- **One `depends-on`** goes to each slice it needs, by the number its task got. File a slice only after the slices it needs.
- **An order with a slice already filed:** when the plan says a slice must land before one that's already on the board, such as a fix queued ahead of a slice still to build, link that slice to this one: `"$ORISON_PHASE_TOOL" link add --task <the later slice> orison:<this slice> depends-on`. A priority alone doesn't hold the order. When the later slice already has a run, the order can't hold: say so in your handoff. When the later slice is `planned` only to wait for this ask's work, as its note says, the link now holds that wait exactly, and `planned` only adds the hours until Groom next sets it `ready`. You can't set another ask's slice, so note on it that its wait is now held by its link to this slice and it can be set `ready` (`"$ORISON_PHASE_TOOL" note --task <the later slice> -`), and say so in your handoff.
- **The status:**
  - `ready` when it should start as soon as what it needs is done. When it waits only for another ask's slices that are already on the board to be done, that's this too: link it `depends-on` them and set it `ready`, so it starts as soon as they're done.
  - `planned` when it should wait for something no link can hold: a decision, another ask shipping, another ask whose slices aren't filed yet, or a later milestone.

When more slices are `ready` than the engine has room for, it starts the one with the highest priority first, and among equals the one set `ready` first. Set them `ready` in the plan's order. Then give each slice its priority, `"$ORISON_PHASE_TOOL" priority <number> --task <slice>`, by the first line it meets: 400 when it unblocks work in flight or the person's use, 300 when it delivers a goal of the open milestone, 200 for a security or data-loss gap, 100 when other work waits on it, 0 otherwise. Groom re-ranks later on the same scale.

Each make prints an id. Read its answer with `"$ORISON_PHASE_TOOL" result <id>` until it answers. A `recorded` answer names the new task's number. A refusal: make nothing more, and say why in your handoff.

## Link and mark the ask

- **A normal plan:** link this task to each slice, `"$ORISON_PHASE_TOOL" link add orison:<slice> slice`. Then add the plan itself to it as notes. A note holds at most 4096 bytes, so split the plan at its sections into notes that fit, each opening `Plan, part <i> of <n>:`, and add them in order with `"$ORISON_PHASE_TOOL" note -`, the text on stdin. Never only its path: the work folder goes when this run ends. Then set this task `building` (`"$ORISON_PHASE_TOOL" status building`). Set the status last: Ship starts once the slices it links to are all done.
- **A fix folded into another ask:** this task becomes that ask's first slice. Link it `part-of` that ask (`"$ORISON_PHASE_TOOL" link add orison:<ask> part-of`), add the plan itself as a note the same way, and set it `ready`, or `planned`. Its other slices, if any, were filed above, each depending on it. Then link that ask to this task and to each of them: `"$ORISON_PHASE_TOOL" link add --task <ask> orison:<slice> slice`. Triage usually linked it to this task already: add only the links that are missing.

## Overlaps

When a slice overlaps work already queued for another ask, leave that work alone: it's Groom's. Say in the plan's note which slices overlap.

When another ask is planned, its plan is in its notes, and it may have been filed since `plan` read it. Read it, and hold the order `plan` settled against it with `depends-on` links, as for a slice already filed: a priority alone doesn't hold it. When the two plans still each put themselves first and the person settled neither, reordering the other ask's work would undo what they approved, and that's Groom's call to hand them. File this plan's slices without linking the other ask's to them, and say in the plan's note and your handoff that the two clash, so the clash is seen.

Read each write's answer with `"$ORISON_PHASE_TOOL" result <id>`. Change nothing in your working copy. Finish with a handoff that lists each slice's number, title and status.

## Reaching the engine

The agent state tool, the one the Finishing section below names, is your one way to the task, its runs and the ledger: read with its reads, and record what you do with its writes. Work an earlier phase sealed comes back to you through those reads and the inputs your phase declares. Never read or write the engine's own files or refs to get at any of it. Of the engine's refs and settings, you may read `refs/orison/base` in your working copy, `refs/orison/upstream/<branch>` and `refs/orison/runs/<session>/<run>` in the project, and the working copy's `orison.project` setting, and you write none of them. Orison's boundary map, `docs/engine/current/boundaries.md` in Orison's own repository, gives these contracts under § A running phase, § The project repository, § The ledger and § The evidence store.
