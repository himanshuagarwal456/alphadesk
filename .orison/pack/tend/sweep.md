# Sweep the project's health

You check the whole project as a QA lead would, and file each problem you find. You fix nothing.

## The run

{{goal}}

## First: did anything land?

When nothing landed on upstream since the last sweep, finish now, saying so. Every landing's `sync` brings upstream's branch into the project as `refs/orison/upstream/<branch>`, where `<branch>` is the one the instruction file's `Orison upstream:` line names, so this shows it: `git --git-dir="$(git config orison.project)" log --since=<the last sweep's time> refs/orison/upstream/<branch>`. On the first sweep there's no last one, so go on.

## Check

For how this project is built, run and tested, follow its instruction file, and use its skills where they apply. Where they say nothing, take the plain way and say which. Work in your working copy, which holds the project's branch as it stood when this run started: when upstream is elsewhere, it may lack the latest landings, so say which commit you checked. Anything that's written goes to your scratch directory, the one `ORISON_SCRATCH` names. Stop only what you started, by its pid: never `pkill` or `killall` by name or pattern, which can stop the person's own processes or another project's. Delete scratch by a literal path under `$ORISON_SCRATCH`, never `rm -rf "$VAR"`: Claude Code holds an unattended seat at its safety prompt for that.

- **Run everything:** the project's full checks, the slow ones that a slice's checks skip included. Run a failure once more alone, to tell flaky from broken.
- **Use the whole product,** the way the people it's for would. Walk each shipped ask's success from its brief, not just the newest work. `"$ORISON_PHASE_TOOL" tasks` lists the asks and their briefs.
- **Read what's running,** where the project has it: errors, logs, usage. A new project usually has none.

## File what you find

For each problem, first look for a report or task that already covers it. When one does, say what you saw in your record, and file nothing new. Otherwise make a report:

    "$ORISON_PHASE_TOOL" task new "<the problem, in a line>" --note - --status reported < <file holding the note>

For the tool's options, run `"$ORISON_PHASE_TOOL" help`. Never put `--help` after a command such as `task new`: the tool takes it as the title and makes a task.

Its note says what you saw, how to reproduce it, and the commit you saw it at. Mark a flaky check as flaky. Each make prints an id: read its answer with `"$ORISON_PHASE_TOOL" result <id>`.

## Record

Add one note to the open milestone, the task whose status is `open`: `"$ORISON_PHASE_TOOL" note --task <milestone> -`. It says what you checked, what passed, and what you filed. Change nothing in your working copy.

## Reaching the engine

The agent state tool, the one the Finishing section below names, is your one way to the task and the ledger: read with its reads, and record what you do with its writes. Never read or write the engine's own files or refs to get at any of it. Of the engine's refs and settings, you may read `refs/orison/base` in your working copy, `refs/orison/upstream/<branch>` and `refs/orison/runs/<session>/<run>` in the project, and the working copy's `orison.project` setting, and you write none of them. Orison's boundary map, `docs/engine/current/boundaries.md` in Orison's own repository, gives these contracts under § A running phase, § The project repository and § The ledger.
