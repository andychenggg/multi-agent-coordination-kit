# Multi-agent coordination kit

English | [简体中文](README.zh-CN.md)

A skill that runs a project with one coordinator and several workers. The coordinator talks to you, splits the work, dispatches it, reviews and merges. Each worker does its task in its own git worktree and hands back test evidence.

The rules are written into the project itself, in `.coordination/` and `AGENTS.md`. You set it up once, and later sessions, or anyone who clones the project, follow the same workflow.

## Install

You need Python 3.11+ and git. Dispatching across several accounts also needs [Orca](https://github.com/stablyai/orca); a single account does not.

```bash
# Claude Code
git clone https://github.com/andychenggg/multi-agent-coordination-kit ~/.claude/skills/multi-agent-coordination-kit
# Codex and other tools that read ~/.agents/skills
git clone https://github.com/andychenggg/multi-agent-coordination-kit ~/.agents/skills/multi-agent-coordination-kit
```

## Use

**New project**: tell your agent "Set up this project with multi-agent-coordination-kit". The workflow is active right away.

**Existing project**: say "Move this project to multi-agent-coordination-kit". The agent lists unmerged branches, worktrees, stashes and existing rules, and works through the handover checklist `docs/ADOPTION.md` with you. Until every box is ticked, the new workflow stays off and no existing file is changed.

After that, just tell the coordinator what you want, for example "Add 'remember me' to the login page". Ask separately for read-only reviews, releases and deployments; workers never do those on their own.

You can also run the script yourself:

```bash
python3 <skill directory>/scripts/kit.py init --preset solo --lang en    # new project
python3 <skill directory>/scripts/kit.py adopt --preset solo --lang en   # existing project, start the handover
python3 <skill directory>/scripts/kit.py activate                        # handover done, switch over
python3 <skill directory>/scripts/kit.py check                           # validate the configuration
python3 <skill directory>/scripts/kit.py upgrade                         # update the rules, keep the configuration
```

`--lang` is `en` or `zh`. It sets the language of the tracker, the checklist and the configuration comments, and the one the coordinator uses with you.

## Presets

| Preset | For | Needs Orca |
|---|---|---|
| `solo` | One subscription, to get started | No |
| `author` | The author's own setup: several providers and accounts | Yes |

### The author's default strategy

The author's subscriptions: Claude Pro ×1, GPT Plus ×14 (13 managed by Orca, plus 1 signed in on the machine itself), Google One Pro ×2.

| Step | Model | Fallback |
|---|---|---|
| Coordinate, plan, merge | Opus 5.6 medium | Sonnet 5.6 medium |
| UI design (interface changes only) | GPT 6.3 Astra high | Gemini Neon high |
| Implementation | GPT 6.2 Sol high | Gemini Neon medium |
| Script tests | Gemini Neon medium | none |
| UI tests (interface changes only) | Gemini Neon high | GPT 6.3 Astra high |

Weekly quota decides which account to use, the 5h quota only whether it can be used right now, and accounts change only between tasks. With Orca, the machine's own `system` account is used last, and the selection returns to it after each worker starts. See [references/accounts.md](references/accounts.md).

This setup fits the author's subscriptions, so change it to match yours. Before using several accounts, check that your provider's terms allow it.

## What you can change

Everything is in the project's `.coordination/config.toml`, described in [references/config.md](references/config.md):

- how many steps there are, their order, and what each one does
- which models each step uses, and how many at once
- how accounts are picked
- how many workers run in parallel, how many fix rounds they get, and how many models are tried

One thing is fixed: there is a single coordinator, and it talks to the developer.

## License

Source-available under [PolyForm Noncommercial 1.0.0](LICENSE). Noncommercial use, changes and redistribution are free. For commercial use, notify the author first, as described in [COMMERCIAL.md](COMMERCIAL.md). The code of your own project is not affected.
