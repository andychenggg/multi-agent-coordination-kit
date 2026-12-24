# config.toml

[中文](config.zh-CN.md)

`.coordination/config.toml` belongs to the project. `kit.py upgrade` changes
only `kit_version`, and removes the two quota estimates if they still have their old
defaults. Run `kit.py check` after every edit; it also runs before each dispatch. Wrong
values stop the dispatch, misspelled keys only give a warning.

## Fixed

There is one `[coordinator]` table, and only the coordinator talks to the developer and
merges. `check` rejects a second coordinator, a `count` on it, and an `integrate` step
that runs in a worker. The coordinator's agent, model and effort can change. An optional
`fallback = { agent, model, effort }` names the model that takes over when the first one
runs out of quota. It replaces the coordinator: end the old session before opening the new one.

## Steps

`[[steps]]` entries run in file order. Add, remove or reorder them freely.

| Key | Values | Meaning |
|---|---|---|
| `id` | unique name | Used in handoff file names |
| `does` | text | What the step does; goes into the worker's task |
| `run` | `coordinator`, `worker` | Who does it |
| `when` | `always`, `ui`, `risk` | `ui` runs only for tasks that change the interface, `risk` only for high-risk tasks: permissions, money, data migration or deletion, concurrency |
| `models` | list of `{ agent, model, effort }` | In order of preference |
| `count` | 1 to the number of models | How many of them start at once, within both `limits` |
| `small_task_model` | `{ agent, model, effort }`, optional | Takes ordinary small tasks while the first model's accounts are short of quota and its own have some to spare |

The first `count` models start together. The rest are fallbacks, used when quota runs
out, when a round makes no progress, or after `max_fix_rounds`. To let two models work on the same step and compare the
results, set `count = 2`; that also doubles its quota use.

Example: an extra review step by a different model.

```toml
[[steps]]
id = "review"
does = "只读审查改动，列出问题、位置和复现条件"
run = "worker"
when = "always"
count = 1
models = [{ agent = "codex", model = "gpt-6.3-astra", effort = "high" }]
```

## Other settings

| Key | Meaning |
|---|---|
| `language` | `en` or `zh`: the language for the developer, the tracker and the changelogs |
| `dispatcher` | `orca` starts workers through Orca. `manual` writes the task file and the developer opens the session |
| `[project]` | Integration branch, tracker and handoff paths, and where worktrees go. Keep `worktree_root` outside the repository and outside synced folders |
| `limits.max_parallel_workers` | Workers running at once, over all steps |
| `limits.max_fix_rounds` | Tries per model on the same problem |
| `limits.max_models_per_step` | Models tried per task and step before the coordinator stops and asks the developer |
| `limits.max_task_fix_rounds` | Fix rounds for the whole task. New steps and subtasks do not reset it. Default 6 |
| `limits.max_task_quota_ratio` | Stop and ask once the steps of a task use, on average, more than this many times the usual quota for their size. Default 3.0 |
| `accounts.strategy` | `weekly_urgency` (Orca only) picks an account for every worker, `current` always uses the selected one. See [accounts.md](accounts.md) |
| `accounts.switch_margin` | Urgency differences up to this share count as equal |
| `accounts.weekly_per_5h_window` | Weekly percent that one full 5h window uses. Learned when omitted, starting at 16. A number fixes it |
| `accounts.use_system_account` | Orca only. The machine's own sign-in, as opposed to accounts managed by Orca. `last`: only when no managed account fits; `any`: like the others; `never` |
| `accounts.task_5h_percent` | 5h quota a small, medium or large task needs. Learned when omitted, starting at 15, 40 and 75. A size you write stays fixed |
| `accounts.ignore_5h` | `true` ignores the 5h quota when picking. Default `false`; accounts without a 5h window use only the weekly quota anyway |
| `accounts.wake_unused_at` | `boot` also wakes accounts whose week has not started, once the last week used this share of all quota. Default 0.80 |
| `accounts.warmup` | The `{ model, effort }` that `boot` uses for each agent; choose the cheapest. Agents not listed are not woken |
