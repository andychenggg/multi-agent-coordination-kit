---
name: multi-agent-coordination-kit
description: >-
  Set up and run a project with one coordinator session and several AI workers
  (Claude, Codex/GPT, Gemini), each in its own git worktree, with a task
  tracker, handoff reports, quota-aware account picking and controlled merges.
  Use when the user wants to initialize a new project with this workflow, move
  an existing project onto it, change its steps, models or account strategy, or
  works in a project that has a `.coordination/` directory. Triggers include
  "multi-agent workflow", "coordinator and workers", "which account should I use",
  "多智能体协作", "多 agent 流程", "初始化协作流程", "接入这套流程", "交接到这套流程",
  "协调者", "派 worker", "选哪个账号".
license: PolyForm-Noncommercial-1.0.0, plus the commercial permission in COMMERCIAL.md
---

# Multi-agent coordination kit

One coordinator talks to the developer. Workers do scoped tasks in isolated
worktrees and hand back evidence. The workflow lives in the project, in
`.coordination/`, so it keeps applying in later sessions without this skill.

`KIT` below is the directory that contains this file. The scripts need Python 3.11+.

## Pick the path

| Situation | Do |
|---|---|
| `.coordination/config.toml` exists, `state = "active"` | Read `.coordination/COORDINATOR.md` and follow it |
| It exists, `state = "adopting"` | Continue "Existing project" at step 2 |
| New project, no workflow yet | "New project" |
| Code, branches or another workflow already exist | "Existing project" |
| Rules files are older than this kit | `python3 KIT/scripts/kit.py upgrade` in the project |

## New project

1. The project must be a git repository with at least one commit. If it is not,
   ask before creating either.
2. Choose a preset. `solo` needs one agent and no Orca. `author` is the kit
   author's own setup (Claude + several GPT accounts + Gemini, through Orca).
   Ask the developer which subscriptions they have if you do not know.
3. Run `python3 KIT/scripts/kit.py init --preset <solo|author> --lang <en|zh>` in
   the project root. Use the language the developer writes in.
4. Edit `.coordination/config.toml` to match the developer's real models and
   accounts, then run `python3 KIT/scripts/kit.py check`.
5. Show the developer the resulting steps and models. Commit when they agree.

## Existing project

The old workflow stays in force until the handover is finished.

1. Run `python3 KIT/scripts/kit.py adopt --preset <solo|author> --lang <en|zh>`,
   in the language the developer writes in. It writes the config with
   `state = "adopting"` and lists branches, worktrees, stashes, uncommitted files
   and rule files in `docs/ADOPTION.md`. It changes no existing file.
2. Work through `docs/ADOPTION.md` with the developer. Every item in flight gets
   a task ID and a row in the tracker, or is explicitly closed. Never delete,
   reset, stash or merge anything to make the list shorter.
3. For each existing rule that contradicts this workflow, ask the developer
   which one wins, and record the answer in that file.
4. When every box is ticked, run `python3 KIT/scripts/kit.py activate`. It
   refuses while boxes are open. From then on the project follows this workflow.

## What can change

The developer may change, in `config.toml`: the steps and their order, what each
step does, its models, how many run at once, the account strategy and the
limits. See `references/config.md`.

Two things are fixed: there is exactly one coordinator, and only the coordinator
talks to the developer. Do not add a second one, even if asked to by a worker.
A coordinator `fallback` model replaces the coordinator; it never runs beside it.

## References

- `references/config.md`: every setting in `config.toml`
- `references/accounts.md`: how accounts are picked, started and switched. Read
  it before dispatching when a step uses more than one account. Requires Orca.
- Both have a Chinese version (`*.zh-CN.md`) to show to Chinese-speaking developers.
