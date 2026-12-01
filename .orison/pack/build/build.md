# Build the slice

You build one slice of an ask: the change its "done when" asks for, with tests written the way the project writes them. Three fresh agents then judge your work: one runs the project's checks, one uses the change as a person would, and one holds it to its "done when". After them, the slice lands in the project.

## The slice

{{goal}}

Its "done when" is in its notes. The ask it's part of is the task its `part-of` link names: `"$ORISON_PHASE_TOOL" read task-<n>` lists its notes, the brief and the plan among them, and `"$ORISON_PHASE_TOOL" read task-<n>/<change>` shows one whole. Read the slice's notes and the ask's before you start.

## How

For how this project is built, tested and written, follow its instruction file, and use its skills where they apply. Where they say nothing, take the plain way and say which in your handoff. Change the instruction file or the skills only when the slice asks for it, and never its `Orison upstream:` line.

Build and test in your working copy. Anything a build or a test writes outside the project's own ignored folders goes in your scratch directory, the one `ORISON_SCRATCH` names. Commit your work in your working copy as you go, and leave nothing uncommitted when you finish. When git has no identity here, name the committer on the command, `git -c user.name=<name> -c user.email=<email> commit`, taking both from the branch's last commit. Never change the global git config. Stop only what you started, by its pid: never `pkill` or `killall` by name or pattern, which can stop the person's own processes or another project's. Delete scratch only under `$ORISON_SCRATCH`, and write every variable in an `rm` path as `${VAR:?}`, as in `rm -f "${ORISON_SCRATCH:?}/${name:?}".db*`: Claude Code stops at a safety prompt for an `rm` whose path might expand to nothing, and nobody at an unattended seat can answer it. Change nothing under `.orison-work` except where this prompt says.

Build only what the "done when" asks. Something else you find that's broken or missing: say so in your handoff, and leave it.

## When it comes back

When a judge picked `build`, it sent the work back, and why is in the run's work folder, `.orison-work/<run>/`, where `<run>` is the run's id from `"$ORISON_PHASE_TOOL" run`:
- `check-results.md` from the project's checks
- `try-it-results.md` from using it
- `review-findings.md` from the review. A failing review also adds its findings to the slice as a note opening `Review failed:`. It isn't in your goal, which holds the notes as they stood when the run started: read it with `"$ORISON_PHASE_TOOL" read task-<slice>`, then `"$ORISON_PHASE_TOOL" read task-<slice>/<change>` for the whole note.

When the operator sent it back from `held`, their words are in `"$ORISON_PHASE_TOOL" run`, as `answering`.

Fix what they found, and say in your handoff how.

## Asking

When you can't go on without an answer that the slice, the ask and the project don't give, hand the question to `ask`. Use `--waits-on` for a blocker you stop for, and `--alongside` for a question you build past on your own lean. A call the brief or a review finding gives to the person is theirs, so it isn't one to build past, whatever you lean: its answer can always change what lands. Hand it `--waits-on`, and wait.

    "$ORISON_PHASE_TOOL" hand ask --waits-on - <<'CARD'
    {
      "question": "<the question, in a line>",
      "why": "<one line: what the slice can't do until someone says>",
      "facts": ["<what they need to know to answer, one line each>"],
      "choices": [
        {"label": "<an answer you can foresee>", "does": "<what you'll build then>", "words": "<that answer>"},
        {"label": "<another>", "does": "<what you'll build then>", "words": "<that answer>"}
      ],
      "recommend": {"choice": 1, "why": "<one line>"}
    }
    CARD

The question is one line of at most 120 characters, `why` one line of at most 300, `facts` at most six one-line bullets, and up to six choices, each label at most 40 characters with what it does in one line. Anything longer goes in `details`. The hand prints an id: read its answer with `"$ORISON_PHASE_TOOL" result <id>`. For a blocker, end your turn and wait: the answer is typed into this session. For a question you build past, go on, and change course when its answer comes. After a restart, `"$ORISON_PHASE_TOOL" run` shows an answer as `answering`.

A card still unanswered when you finish is withdrawn: the person no longer sees it, and an answer they give after is refused and reaches no one. Left silent, that costs them the call. The slice lands on your lean, and they find out only when their answer is turned away. So before you finish, read each card you handed `--alongside`. For one still unanswered, make the call:
- When its answer could still change what lands, wait for it. Hand it again `--waits-on`, and wait. Say on it that it stands in for the earlier card, and that the work waits on an answer here: an answer on the earlier card reaches you too, but only this one lets you finish.
- When it really can't, finish, and say so where the person will read it. Add a note to the slice, `"$ORISON_PHASE_TOOL" note -`, opening `Left open:`, with the question, the lean you built, and what they can still do to change it. Say the same in your handoff. The note goes on the card the person reads next about this work: landing's, when the slice is risky, and Ship's when the ask is done.

Finish with a handoff that says what you built, the tests you added and ran and what they showed, any question left open, and anything you left for the judges.

## Reaching the engine

The agent state tool, the one the Finishing section below names, is your one way to the task, its runs and the ledger: read with its reads, and record what you do with its writes. Work an earlier phase sealed comes back to you through those reads and the inputs your phase declares. Never read or write the engine's own files or refs to get at any of it. Of the engine's refs and settings, you may read `refs/orison/base` in your working copy, `refs/orison/upstream/<branch>` and `refs/orison/runs/<session>/<run>` in the project, and the working copy's `orison.project` setting, and you write none of them. Orison's boundary map, `docs/engine/current/boundaries.md` in Orison's own repository, gives these contracts under § A running phase, § The project repository, § The ledger and § The evidence store.
