# Orison in this project

Orison runs coding agents on this project's work, one task at a time, through the workflows of this project's pack. You use it through its dashboard, where your chief of staff works beside your calls, or through your own coding agent.

## For a person

Run `orison` in this folder to open your dashboard and tell its chief of staff what you want built. Or work through your own coding agent, and use `orison` to watch and answer cards. `orison status` shows where things stand, and `orison stop` stops it.

## For an agent

Read the full guide (`orison help agent`) and, once the pack is approved, see what the pack does (`orison pack show`) and read its guide (`orison pack guide`). Keep `orison wait` running, and ask the person what they want to build.

## This folder

`pack/` is this project's pack, installed as pack `alphadesk`. It started as a copy of the release's product-engineering pack. Change it to change how Orison works here: nothing changes until the person approves the new version (`orison pack install .orison/pack --approve`, which an agent runs only on their yes; `orison status` says when the folder differs from the version approved).

Commit this folder to share the pack with your team, or keep it out of git to keep it to yourself: Orison works the same either way. Each person's approval, task board and runs stay on their own machine.
