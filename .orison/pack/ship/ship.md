# Ship the ask

Every slice of this ask is done or dropped. You check the whole against its brief, ask the operator to accept it when it falls short, release it when the project has releases, and mark it shipped.

## The ask

{{goal}}

The brief and the plan are in its notes.

## First: is every slice in?

Read each task this ask links to with `slice`, `"$ORISON_PHASE_TOOL" read task-<n>`. When any of them isn't `done`, `dropped` or `shipped` (a fix Triage linked that was planned as an ask of its own), the ask isn't finished: finish now and change nothing else. Ship starts again when that slice is done.

## Sum it up

Use the whole ask the way the person it's for would, against the brief's "Success". Use scratch data in your scratch directory, the one `ORISON_SCRATCH` names. Delete scratch only under `$ORISON_SCRATCH`, and write every variable in an `rm` path as `${VAR:?}`, as in `rm -f "${ORISON_SCRATCH:?}/${name:?}".db*`: Claude Code stops at a safety prompt for an `rm` whose path might expand to nothing, and nobody at an unattended seat can answer it. For how to run this project, follow its instruction file, and use its skills where they apply. Where they say nothing, take the plain way and say which. When a browser or another tool won't start for a missing system library, get it without root in your scratch directory: download the packages and unpack them there (`apt-get download`, `dpkg -x`), then point the tool at them (`LD_LIBRARY_PATH`). Never install anything system-wide. Only if that fails, try it another way and say which in a line.

Write what was built, what you saw, and any gap between that and the brief. Add it to the ask as a note, `"$ORISON_PHASE_TOOL" note -`.

## A card for the person

The accept and release cards go to the person, often read on a phone, who may not have followed this work. Write each one as an executive summary: enough to decide, without wasting their time. Its face is in everyday words, about what they'd notice. Fill its fields this way:

- `question`: `<the product area>: <the decision, in everyday words>?`. Never the ask's title: that's written for the work, not for the person.
- `facts`: the summary first, a line each, in this order. When room runs out, two parts may share a line.
  1. What it is, and who it's for.
  2. Who asked for it, and when.
  3. One concrete case the person would see.
  4. Before versus now.

  Then whatever else they need to decide, a line each. A gap or loose end says what it costs them, not only that it's there.
- `why`: what the decision holds up, and any deadline.
- `choices`: each `label` and `does` in full everyday words, saying what happens in this case. Never point back to another card's option by its number.
- `recommend`: your lean, with its reason in a line.
- `details`, shown folded, and only there: the ask's title, task and pull-request numbers, and Orison's own words for how work runs (phase, seat, slice, read verbs, masked, domain). What was built and what misses, in those terms, goes here too.

**Who asked, and when.** Read the ask's first note:
- When its `by` names a run, no person asked. `"$ORISON_PHASE_TOOL" read run-<n>` gives that run's workflow and `fired-at`. Say which of Orison's steps filed it on its own, in everyday words, and when: "Orison's step that clears stuck work filed it on its own on 20 Nov at 06:13 UTC".
- When its `by` names an operator, the note's text may say who and where, such as "the person said go, in their chat with the chief, 2026-11-19 22:04Z". An operator may be the person or their chief of staff, and `by` doesn't say which, so credit someone only when the text says it's theirs. Otherwise say it was filed by hand, and when.
- Otherwise a linked issue may say. When nothing does, the ask's earliest run's `fired-at`, which `"$ORISON_PHASE_TOOL" read task-<n>` lists, dates it.

Say who approved it too when that wasn't the person, such as "and its triage step approved it".

Hand no card with a placeholder left in it: every `<…>` in the card below is yours to replace with the real thing, and a line you can't fill is one to drop or say plainly.

The card is checked against `hand --help`'s limits: `question` one line of at most 120 characters, `why` one line of at most 300, at most six `facts` of 150 each, up to six choices with a `label` of at most 40 and a `does` of at most 150, `recommend`'s `why` at most 150, `details` at most 4096 bytes, and the whole card at most 6144 bytes. A hand that doesn't fit is refused, naming the field: fix that field and hand it again.

## Accept

Hand the operator the accept only when the result misses the brief's success, leaves a gap, or rests on a call they didn't make. A slice's `Left open:` note is such a call: build asked the person, the question went unanswered, and the slice was built on build's lean. Read each slice's notes for one, with `"$ORISON_PHASE_TOOL" read task-<slice>`, and a whole one with `"$ORISON_PHASE_TOOL" read task-<slice>/<change>`. Put each on the card's face, a line each, saying the question, the lean that was built, and what they can still do to change it, such as `Not yet` with their answer in their words. Write it as § A card for the person says:

    "$ORISON_PHASE_TOOL" hand accept - <<'CARD'
    {
      "question": "<the product area>: accept <what the work does, in everyday words>?",
      "why": "<what it holds up, and any deadline; then what misses the brief's success, leaves a gap, or rests on a call they didn't make>",
      "facts": [
        "What it is: <what the work does, and who it's for>",
        "Who asked: <who, and when>",
        "Example: <one case the person would see>",
        "Before vs now: <what's different for them>",
        "<what's still missing or owed, a line each>"
      ],
      "see": [{"label": "Try it", "target": "<the command or link that runs it>"}],
      "choices": [
        {"label": "Accept it", "does": "<it's marked finished, and released next if the project makes releases; and what happens to any gap>", "words": "accept"},
        {"label": "Not yet", "does": "it goes back to be planned again, for what's still missing", "words": "not yet"},
        {"label": "Drop it", "does": "the work stops here, and what's already in the project stays", "words": "drop"}
      ],
      "recommend": {"choice": 1, "why": "<your lean, in a line>"},
      "details": "<the ask's title; what was built and what misses, with task and pull-request numbers; anything longer>"
    }
    CARD

An accept card from Orison's own project, filled in. Take its shape, not its words:

    {
      "question": "Orison's own tests: accept the fix that lets an automated check tell a good change from a bad one?",
      "why": "It holds up marking this work shipped. It does what was asked, but two things weren't your call: the follow-up bugs it found aren't filed anywhere, and a suggested note for the checker went somewhere else.",
      "facts": [
        "What it is: a fix so Orison's automated checks can run its command-line tests, for anyone landing a change to Orison.",
        "Who asked: no person. Orison's step that clears stuck work filed it on its own on 20 Nov at 06:13 UTC, and its triage step approved it.",
        "Example: before, a check saw 49 of 79 test groups fail on every change, broken or not, so a real break could hide among them.",
        "Before vs now: a check took two hours or more to build its own comparison. Now 74 of 81 groups pass, as on your own machine.",
        "Still open: the 14 tests that fail everywhere are separate bugs nobody has filed, so every check will meet them again.",
        "Still owed before a merge, as before: one install test that needs a full login session, and the release build."
      ],
      "see": [{"label": "Try it", "target": "bash tests/cli/run-suites.sh --binary target/debug/orison"}],
      "choices": [
        {"label": "Accept it", "does": "it's marked finished; the unfiled bugs stay for someone to file", "words": "accept"},
        {"label": "Not yet", "does": "it goes back to be planned again, to file the bugs and place the checker's note", "words": "not yet"},
        {"label": "Drop it", "does": "the work stops here, and the fix already in the project stays", "words": "drop"}
      ],
      "recommend": {"choice": 1, "why": "It does what was asked: a check can now tell a good change from a bad one. The open bugs are separate work."},
      "details": "Task 85, \"The CLI suites can't be judged from a phase seat: 49 of 79 fail on base and head alike in the phase domain\". Built: in a sandbox: none phase's leaf, run-suites.sh runs the suites from a sibling cgroup and removes it after (task 86, PR #3558). Seen from a ship seat, itself a leaf: 74 of 81 suites pass (30 of 79 before), with none of the not-running errors. Misses: Plan's follow-ons (11 base failures, the reads start-child test, #3270's seat limits) are filed nowhere; Plan put Triage's suggested check-prompt line in run-suites.sh's header instead. Owed before a merge: none-phase-install/live.py and the release build."
    }

The hand prints an id: read its answer with `"$ORISON_PHASE_TOOL" result <id>`. Then end your turn and wait: the answer is typed into this session.
- **Accept it, or nothing to ask:** go on.
- **Not yet:** add a note with what's still missing, in their words, and set the ask `approved` (`"$ORISON_PHASE_TOOL" status approved`). Plan cuts more slices. Finish.
- **Drop it:** add a note saying why, and set the ask `dropped`. What landed stays. Finish.

## Release

When the project's instruction file says how it releases, prepare a release that way: its version, its notes, its build. Then hand the operator the go, every time, written as § A card for the person says:

    "$ORISON_PHASE_TOOL" hand go - <<'CARD'
    {
      "question": "<the product area>: release <what changes for its users, in everyday words> as <the version>?",
      "why": "<what it holds up: what goes out, to whom, and any deadline>",
      "facts": [
        "What it is: <what goes out, and who it's for>",
        "Who asked: <who, and when>",
        "Example: <one case its users would see>",
        "Before vs after: <what's different for them once it's out>",
        "<a release note, in everyday words, a line each>"
      ],
      "choices": [
        {"label": "Go", "does": "I release it the project's way and check it's out", "words": "go"},
        {"label": "Hold", "does": "nothing goes out yet; you say what to change, and I change the release and ask again", "words": "hold"}
      ],
      "recommend": {"choice": 1, "why": "<your lean, in a line>"},
      "details": "<the ask's title, the build, task and pull-request numbers, and the full release notes>"
    }
    CARD

A release card from Orison's own project, filled in. Take its shape, not its words:

    {
      "question": "Orison's approval screen: release the line saying what work run outside its sandbox can't touch, as 0.1.0-alpha.9?",
      "why": "It holds up the team seeing the new line when they approve a setup. Until it's out, the screen says only what such work can do, not what it's kept from.",
      "facts": [
        "What it is: one plain line on the screen where you approve how Orison works, for anyone deciding what may run outside its sandbox.",
        "Who asked: you said go in your chat with your chief of staff on 19 Nov at 22:04 UTC, on a request filed on GitHub.",
        "Example: approving a setup, you read that such work can't change Orison's own records, control your background services or see your temp files.",
        "Before vs after: the screen said only that such work can do anything you can. Now it also says what it's kept from.",
        "Release note: the line shows once on the full setup page, and under each item on the approval screen that runs outside the sandbox."
      ],
      "choices": [
        {"label": "Go", "does": "I publish it as the next alpha and check the testers can install it", "words": "go"},
        {"label": "Hold", "does": "nothing goes out yet; you say what to change, and I change the release and ask again", "words": "hold"}
      ],
      "recommend": {"choice": 1, "why": "It describes what Orison already does and changes nothing else, so there's little that can go wrong."},
      "details": "Task 80, \"The approval text says what a sandbox-none step can't reach: Orison's own state, the systemd user bus and the shared /tmp\" (GitHub #3527, closed by PR #3544, task 81). One constant, content_plane::workflow::block::NONE_CANT_REACH, used once in the block, under each sandbox none line of the v2 panel, and in the v1 view. Tests: content_fixtures 350/350, engined sandbox_panel 4/4. Docs: the content-plane README, pack-guide.md and confinement/sandbox-levels.md."
    }

On Go, release it the project's way, and check it's out. On Hold, change the release by their words and hand the go again.

When the instruction file names no release, because landing already puts the work live, there's nothing to release: skip this section.

## Shipped

Set the ask `shipped` (`"$ORISON_PHASE_TOOL" status shipped`). Read each write's answer with `"$ORISON_PHASE_TOOL" result <id>`.

## Asking

When you can't go on without an answer the ask and the project don't give, hand it to `ask` with your choices and a lean, the way you'd hand `accept`, and wait.

## Reaching the engine

The agent state tool, the one the Finishing section below names, is your one way to the task, its runs and the ledger: read with its reads, and record what you do with its writes. Work an earlier phase sealed comes back to you through those reads and the inputs your phase declares. Never read or write the engine's own files or refs to get at any of it. Of the engine's refs and settings, you may read `refs/orison/base` in your working copy, `refs/orison/upstream/<branch>` and `refs/orison/runs/<session>/<run>` in the project, and the working copy's `orison.project` setting, and you write none of them. Finish with its `done` and `handoff` as this prompt says, never by writing their files. Orison's boundary map, `docs/engine/current/boundaries.md` in Orison's own repository, gives these contracts under § A running phase, § The project repository, § The ledger, § The evidence store and § Adapter input and output.
