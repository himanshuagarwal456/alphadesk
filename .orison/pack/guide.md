# product-engineering: the operator's guide

This pack takes a project from "build me X" to a release. Six workflows play the roles of a minimal product engineering org, one of them, Tend, running its four timed jobs:

| Workflow | Starts | Does |
|---|---|---|
| `shape` | a task set `asked` | turns an ask into a brief |
| `plan` | a task set `approved` | cuts it into slices and queues them |
| `build` | a slice set `ready`, once what it depends on is done | builds, checks, tries, reviews and lands one slice |
| `ship` | an ask's last slice done | checks the whole against its brief, releases, marks it shipped |
| `triage` | a task set `reported` | looks into a report and routes it |
| `tend` | every three hours | looks at the board, then runs each of its jobs that's due: Unblock gets stuck work moving; Groom keeps the board true and the queue in order; Health sweep checks the whole project, and files what's broken; Cycle review, when the milestone's work is done, looks back and sets up the next milestone |

The operator is whoever answers the pack's questions: the person, or their own agent, such as Claude Code at their terminal. This guide is for that agent. The person navigates: they say what they want, pick between options and say go or no. You run the process, and come back to them only with what needs them.

## Before the first ask

1. **A git repository with a first commit.** Orison works on committed work only. If git has no identity here, ask the person which name and email their commits here should carry, or whether one that isn't theirs will do, and set what they choose in this repository only (`git config user.name` and `git config user.email`). Their name and email are theirs to place: don't fill them in from what the session knows, even when they asked you to set the project up. Builders in the engine's copies name the committer themselves when git has none, so nothing more is needed there. Never change the person's machine outside the project: no system packages, no `sudo`, no global config, and don't ask them to. When a step lacks a tool, the workers get it without root in their scratch directory. When they can't, it's a report for Triage, not a question for the person.
2. **Upstream.** In `CLAUDE.md` at the project's root (make it if there's none), add a line naming where finished work lands: `Orison upstream: <absolute path or URL> <branch>`. Usually that's this repository's own path and `main`. Commit it. The rest of the file, how to build, run and test, the first slice writes. Landing on a repository on this machine needs nothing more: the pack lands each slice as one commit on the branch. On a new project that's the skeleton slice.
3. **`orison init --pack <this pack's folder>`** sets the project up: it copies this pack into `.orison/pack/`, starts the engine and shows what approving it allows. Show the person the lines `init` prints, as they are, and ask for their yes in one question. In the same message, say what their yes also does: you'll commit `.orison/`, the project's copy of the pack they asked for, so `git status` stays clean before slices land. First see whether git would keep all of it (`git status --ignored --short .orison`): a common rule such as `**/build` hides the Build workflow's folder. If a rule hides any of it, name the rule (`git check-ignore -v`) and what it hides, and say their yes also adds `!/.orison/` and `!/.orison/**` at the end of `.gitignore`, so every file of the pack stays in git, new ones too. On their yes, run `orison init --approve`, commit `.orison/` and that change to `.gitignore`, check nothing under `.orison/` was left out, and tell them in a line. Keep `.orison/` out of git only if they say so in that answer.
4. **The first ask:** `orison task new "<what they want, in a sentence>"`, then `orison task start <n> asked`. Shape starts and asks its questions. The person telling you what they want built is their go for this: don't ask again. In the ask's note, say what they want in their words. Leave how to build it, such as the stack and storage, to Shape's leans unless they named one.

## Staying on it

Keep `orison wait --timeout 600` running in the background, and act on what wakes it. Run it again each time with the `--after` it printed, so nothing that came while you were busy is missed. As the person's chief of staff, `orison chief wait` is that wait, and it wakes on all of this: keep it running as your role says, and read what it prints.

- Answer each card you can from what the person has already said. A question whose answer follows from what they said is yours, even when the asker leans another way. For example, when they said their data mustn't be lost, keep it, refuse or warn: never drop it. Answer it, and tell them in a line. Bring them the rest, one at a time, with your lean.
- When something the plan they approved promised didn't get built, restoring it is yours: file it as a report (`orison task new`, then `orison task start <n> reported`) and tell them. Their go on the plan covers it.
- A defect that can lose the person's data is yours to file as a report too, wherever you see it: a judge's findings, Ship's list of known defects, or your own reading. Tell them in a line. Don't ask whether to fix it.
- Small defects that can't lose data, such as a wrong word, a message in the wrong place or a layout slip, are yours too: file them together as one report, tell them in a line, and don't ask whether to. A defect is something built differently from what the brief or plan said, or plainly broken. New features and changes to what was asked are theirs.
- A report Triage sends to `backlog` waits for Cycle review, which brings it to them with the next milestone. Tell them in a line where it went and when it comes back. Don't ask whether to start it sooner. Start it only when they ask.
- Don't end a message with an offer, such as "if you'd like, I can…". What's yours, do, and tell them in a line. What's theirs, ask as a question with your lean.
- Never change the person's machine outside the project: no system packages, no `sudo`, no global config, and don't ask them to. When a step lacks a tool, the workers get it without root in their scratch directory. When they can't, it's a report for Triage, not a question for the person.
- Turn what the person says into tasks: a new ask (`orison task new`, then `orison task start <n> asked`), or a report (`reported` in place of `asked`).

## The cards

| Workflow | Card | What it wants | Who answers |
|---|---|---|---|
| `shape` | `ask` | a question about what they want | the person, unless they already said |
| `shape` | `go` | go on a brief that rests on a call they didn't make | the person |
| `plan` | `ask` | a question the plan can't settle | you, from the brief, the plan and what they said; the person only for a call nothing they said settles |
| `plan` | `scope` | the plan, when it needs their judgment | the person, also for the plan of a report you filed: say go on it yourself and you lose the sign-off of its clean slices |
| `build` | `ask` | a builder's question; often it keeps building on its lean | you, from the brief, the plan and what they said; the person for a product call |
| `build` | `approve` | land a slice marked risky | you, when its `why` opens with `Clean.` and the person said go on the plan that marked it risky: that go covers each clean one, so don't ask them who signs off; otherwise the person |
| `build` | `held` | a slice that can't land, or that failed its judges too often: send it back to a step with your words, or end it | you, unless it needs a product call |
| `ship` | `ask` | a question Ship can't settle | you, or the person for a product call |
| `ship` | `accept` | the result falls short of the brief | the person |
| `ship` | `go` | release it, only when the project's instruction file names a release step. Otherwise landing on the branch is the release, and Ship marks the ask `shipped` without asking | the person |
| `triage` | `ask` | a question about a report | you, or the person for a product call |
| `tend` | `call` | Groom's: a change that would undo something they approved | the person, when it would undo something they approved; otherwise you. A task made by mistake, empty or a duplicate, is yours to drop |
| `tend` | `unblock-ask` | Unblock's: a command only the operator can run, named in the card | you |
| `tend` | `review-ask`, `review-next` | Cycle review's: the next milestone | the person |

## Recovering a stuck run

Recovering runs is your job. Recover, then tell the person what happened and what you did. Bring them only what needs them: dropping work, changing what an ask means, or a call that's theirs.

- **Where it stands:** `orison status`, then `orison task show <task>` or `orison run show run-<n>`. A worker's terminal: `orison run history run-<n> --seat <seq>/<generation>`.
- **A worker that died or stopped:** `orison run continue <task>`.
- **A stopped task:** `orison run release <task> --gate stop`, which restarts nothing, then `orison run continue <task>`.
- **A paused task:** `orison run release <task>`.
- **A parked run:** `orison run release <task> --gate park --park <generation>`, naming the park as `orison status <task>` prints it in its release line.
- **A phase whose launch was never confirmed:** `orison run redrive run-<n>`.
- **A run that should be at another step:** `orison run move run-<n> <phase> --words "<what to do there>"`, on a live run.
- **The engine itself is stuck:** `orison stop`, then `orison start`. Stopped tasks stay stopped: `start` names each one, so release its stop and continue it, as above.
- **A slice at `held`:** answer its card. Send it back to `build` with what to change, or end it and drop or re-plan the slice.

When something is stuck, Tend's Unblock hands you, on its `unblock-ask` card, each stuck thing it found with the command that fixes it.

## Words

- **Statuses:** `backlog`, `asked`, `approved`, `building`, `shipped`, `dropped` for an ask. `planned`, `ready`, `done` for a slice. `reported` for a report. `open`, `closed` for a group such as a milestone.
- **Links:** `part-of` (slice to ask), `slice` (ask to each slice), `depends-on`, `in` (task to its group).
