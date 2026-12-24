# Multi-agent coordination kit for Claude Code and Codex

English | [简体中文](README.zh-CN.md)

**multi-agent-coordination-kit is a skill for solo developers who code with AI agents such as Claude Code, Codex and Gemini. It sets up a workflow in your git repository: one coordinator session plans, reviews and merges, and worker sessions each write code in their own git worktree and hand back a report with test results.**

It helps if you have run into these problems:

- Two agents edit the same checkout and overwrite each other's work.
- A new session does not know what the last one decided or tried.
- An agent says "done", and you find out later that the tests never ran.

It is a set of rules and two small Python scripts, not an app or a server. The rules live in your repository as plain files, so every later session follows them, whichever agent you use.

Free for noncommercial use. Building a product you sell counts as commercial use: that is free too, but [tell the author first](COMMERCIAL.md).

<!-- Demo GIF goes here: docs/assets/demo.gif -->

## Quick start

You need git, Python 3.11 or newer (`python3 --version`), and at least one coding agent. The Python that comes with macOS is older; `brew install python` gets a current one. Windows is not supported.

**1. Install the skill** for the agent that will coordinate.

Claude Code:

```bash
git clone https://github.com/andychenggg/multi-agent-coordination-kit ~/.claude/skills/multi-agent-coordination-kit
```

Codex, and other tools that read `~/.agents/skills`:

```bash
git clone https://github.com/andychenggg/multi-agent-coordination-kit ~/.agents/skills/multi-agent-coordination-kit
```

**2. Set up your project.** Open the agent in your project and say which subscriptions you have, for example:

> Set up this project with multi-agent-coordination-kit. I have one Claude subscription and one ChatGPT Plus subscription, and I don't use Orca.

If the project already has code, the agent first lists unmerged branches, worktrees, stashes and existing rule files, and goes through a handover checklist with you. Until that is finished, the new workflow stays off and none of your existing files change.

**3. Ask for a feature.** The coordinator writes a task file and tells you which agent to open and what to paste. When the worker is done, go back to the coordinator, which reviews, tests and merges.

## What a task looks like

A real run with the `solo` preset: Claude coordinated and Codex wrote the code.

1. **You ask the coordinator:** "Add a --month option to the report command, and an export command that writes the expenses to a CSV file."
2. **It writes [a task file](docs/example/R01-task.md)** with the scope and acceptance commands, and gives you one line to paste into Codex.
3. **Codex works in its own worktree and branch,** then leaves [a report](docs/example/R01-report.md): 9 of 9 tests passed.
4. **The coordinator reviews and merges,** runs the tests again on `main`, updates [the tracker](docs/example/TRACKER.md), and tells you about a safeguard the worker added that was not in the task.

The [full example](docs/example/README.md) has the messages, the timings and what this run does not prove.

## Who starts the workers

| | `solo` preset | `author` preset |
|---|---|---|
| For | One or two subscriptions | Several providers and accounts |
| Starting a worker | **You open the session** and paste the line the coordinator gives you | The coordinator starts it through [Orca](https://github.com/stablyai/orca) |
| Default models | Claude for everything. Name other models during setup, or change them in the config | See [the author's setup](docs/author-setup.md) |
| Tried on a real task | Yes, see the example above | Not yet end to end; only its scripts are tested |

## What it adds to your project

| File | Purpose |
|---|---|
| `.coordination/config.toml` | Your steps, models and limits. [All settings](references/config.md) |
| `.coordination/COORDINATOR.md`, `WORKER.md` | The rules for each role |
| `.coordination/dispatch.py`, `pick_account.py`, `quota.py` | Start and continue workers, pick accounts, learn quota use (Orca only) |
| `.coordination/usage.py`, `check_config.py`, `build-lock.sh`, `NOTICE` | Tells a worker when to hand over; checks the settings; runs heavy builds one at a time; license notice |
| `AGENTS.md`, `CLAUDE.md` | A short block that points every session to the rules. Your own text stays |
| `docs/TRACKER.md`, `docs/handoffs/` | Task status and worker reports |

You can change the number of steps, what each one does, its models, how many run at once, and when to stop retrying. One thing is fixed: there is a single coordinator, and only it talks to you.

**What is enforced, and what is not.** `kit.py check` rejects an invalid configuration, such as a second coordinator, and `kit.py activate` refuses an unfinished handover. Everything else, such as staying in scope or not pushing, is an instruction to the agents. They can still get it wrong, so keep your normal permission settings and look at what gets merged.

## How it compares

Checked against each project's documentation on 2026-12-23.

| | What it is | Choose it when |
|---|---|---|
| **This kit** | Rules and scripts in your repository, for any agent that reads `AGENTS.md` | You want Claude Code, Codex or others to follow one written process, and you are fine with opening worker sessions yourself |
| Claude Code [subagents](https://code.claude.com/docs/en/sub-agents) and [agent teams](https://code.claude.com/docs/en/agent-teams) | Built into Claude Code. Agent teams are experimental and off by default | You only use Claude and want it to split work for you |
| [Orca](https://github.com/stablyai/orca) | A desktop app that runs many agents in parallel worktrees and can start workers for you | You want a visual workspace. This kit can use it to start workers |
| [oh-my-claudecode](https://github.com/Yeachan-Heo/oh-my-claudecode) | A Claude Code plugin with team modes. It can also start Codex and Gemini workers in tmux | You work mainly in Claude Code and want automation out of the box |
| [ultraswarm](https://github.com/fubak/ultraswarm) | A Node program that splits a job, runs several coding CLIs in worktrees, reviews and merges | You want the whole run automated and have at least two worker CLIs signed in |

**This kit is not a good fit if** you want agents to run unattended, most of your changes are small enough for one session, your project is not in git, or you work on Windows.

## FAQ

**How do I use Claude Code and Codex on the same project without them overwriting each other?**
Give each one its own git worktree and branch, and let one session do the merging. This kit writes that down as rules both agents read: workers commit only on their own branch, and only the coordinator merges.

**Can I use it with only one subscription?**
Yes, with the `solo` preset. The coordinator and the worker can be two sessions of the same agent. You still get isolated worktrees, task files and reports, but both sessions use the same quota.

**Does it start the other agents for me?**
Not with `solo`: you open each worker session yourself. With `author`, the coordinator starts them through Orca.

**What happens when a session hits its usage limit halfway through?**
Workers are told to commit after each working part and keep their report up to date. A new session, on any agent or account, can continue from the last commit and that report instead of from the chat.

**Does it use more tokens than a single session?**
Usually yes, because every new session has to read the rules and the code again. For a small change, one session is cheaper. The rules tell the coordinator not to split work unless the parts can be tested separately.

**Why not just write my own AGENTS.md?**
You can, and for one agent that is often enough. This kit adds separate rules for each role, a task tracker, a report template, a handover checklist for existing projects and a configuration check.

**Is it open source?**
The source is public, but the license restricts commercial use, so it does not meet the [Open Source Definition](https://opensource.org/osd). "Source-available" is the accurate term.

## Update and remove

Update the skill, then refresh each project. Your `config.toml` settings are kept:

```bash
KIT=~/.claude/skills/multi-agent-coordination-kit
git -C $KIT pull
python3 $KIT/scripts/kit.py upgrade    # run this in your project
```

To remove it from a project:

1. Delete the `.coordination/` folder.
2. In `AGENTS.md`, delete the block between the two `multi-agent-coordination-kit` comments, including the comments.
3. In `CLAUDE.md`, delete the `@AGENTS.md` line if you did not have it before.
4. Keep or delete `docs/TRACKER.md`, `docs/handoffs/` and `docs/ADOPTION.md`. They are your project's records.

You can also run the setup without an agent:

```bash
KIT=~/.claude/skills/multi-agent-coordination-kit
python3 $KIT/scripts/kit.py init --preset solo --lang en     # new project
python3 $KIT/scripts/kit.py adopt --preset solo --lang en    # existing project: start the handover
python3 $KIT/scripts/kit.py activate                         # handover finished: switch over
python3 $KIT/scripts/kit.py check                            # validate the configuration
```

`--lang` is `en` or `zh`. It sets the language of the tracker, the checklist and the configuration comments, and the one the coordinator uses with you.

## Help and license

Questions and bug reports are welcome in [Issues](https://github.com/andychenggg/multi-agent-coordination-kit/issues), in English or Chinese. Changes are listed in the [changelog](CHANGELOG.md).

Licensed under [PolyForm Noncommercial 1.0.0](LICENSE), with [permission for commercial use after notifying the author](COMMERCIAL.md). The license covers this kit's files, not the code of your project.
