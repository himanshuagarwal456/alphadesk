# Look

Tend wakes every three hours. You look at the board and the runs, and name the jobs that are due, so that nothing more starts when nothing needs doing. You only read: don't read the project's code, explore it, or fix anything.

## The run

{{goal}}

## Read

Read only these:
- `"$ORISON_PHASE_TOOL" tasks`: every task, with its status, links and notes, as it stood when this run started. A task's `at-seq` is the seq this run read the board at, the same on every task: it doesn't say when the task changed. Each note and link carries its own `seq` and `by`, who wrote it.
- `"$ORISON_PHASE_TOOL" read runs`: the live runs and the most recent others. To see which steps a run took, and when, read it: `"$ORISON_PHASE_TOOL" read run-<n>`. It shows the live runs and the last 20 that ended, so a step that ran before them isn't in view, though it ran. Groom and Sweep each add a note to the open milestone when they run, and its `seq` and `by` show one older than the window.
- `"$ORISON_PHASE_TOOL" read requests/call`: the calls Groom handed the operator, and which were answered.

## What's due

Name each job that's due, in this order:
- **unblock:** something is stuck. A run parked or failed; a run whose step is working but quiet a long time; a task in a status that starts a workflow with no run on it: `asked`, `approved`, `reported`, or `ready` with every task it `depends-on` done; or an ask `building` with no run on it or on any of its slices. A run waiting on a card isn't stuck, the person's or the operator's, such as Ship waiting on its `accept` or `go` card: the card is theirs to answer. A parked run is stuck, even though its park shows the operator a card.
- **groom:** something happened since the last `groom` step handed on, at the seq `read run-<n>` shows for that handoff: a run other than a Tend run started or ended; a task gained a note or link with a later `seq` that no Tend step wrote (its `by` names the step); a `call` Groom handed was answered; or a `planned` slice's wait is over. A task's `at-seq` is never a change. When no `groom` step is in view, by its run or its note on the open milestone, it's due once the board holds something for it to put right or order: work not yet done (`ready`, `planned`, `reported`, `backlog`, an ask `building`), a task made by mistake, or a link that's missing.
- **sweep:** it checks the whole project once new work is in it, so it's due when an ask shipped or a `build` run landed since the last `sweep` step ran: a `ship` run that set its ask `shipped`, or a `build` run that landed, ending after that step. New work is what it checks, so a recent sweep doesn't hold it off. When no `sweep` is in view, by its run or its note on the open milestone, it's due only when a `build` run in view landed, or a `ship` run in view shipped, after the oldest run in view.
- **review:** it looks back on a finished stretch of the person's work and sets the next milestone. The current stretch is the asks linked `in` the open milestone plus every ask made after it was set (numbered higher); with no milestone open, it's every ask. It's due when the stretch has at least one finished ask (`shipped`, `done` or `dropped`) and none still in flight (`asked`, `approved` or `building`). A `backlog` ask isn't in flight, so it doesn't hold review off. Nor does a report, a task that came in `reported`, as Triage's write-up note on it shows (its `by` names a Triage step), though it reads `approved` or `building` once Triage sends it on to be fixed: a fix that's still building doesn't leave the person's asks unfinished. A fix an ask can't ship without is linked to that ask as a slice, and holds review off through it. Not while a `review` is live or waiting on the operator.

Never name a job that's live in another Tend run.

## Finish

Write the jobs due, one per line and in that order, to `due` in the run's work folder, `.orison-work/<run>/due`, where `<run>` is the run's id from `"$ORISON_PHASE_TOOL" run`. Write it with the Write tool. Then `"$ORISON_PHASE_TOOL" done -`, on stdin the same list with a line each on why, or `nothing due`. Then hand off to the first job listed, `"$ORISON_PHASE_TOOL" handoff --next <job>`, or to `rest` when none is due.

## Reaching the engine

The agent state tool, the one the Finishing section below names, is your one way to the task, its runs and the ledger: read with its reads, and record what you do with its writes. Work an earlier phase sealed comes back to you through those reads and the inputs your phase declares. Never read or write the engine's own files or refs to get at any of it. Of the engine's refs and settings, you may read `refs/orison/base` in your working copy, `refs/orison/upstream/<branch>` and `refs/orison/runs/<session>/<run>` in the project, and the working copy's `orison.project` setting, and you write none of them. Finish with its `done` and `handoff` as this prompt says, never by writing their files. Orison's boundary map, `docs/engine/current/boundaries.md` in Orison's own repository, gives these contracts under § A running phase, § The project repository, § The ledger, § The evidence store and § Adapter input and output.
