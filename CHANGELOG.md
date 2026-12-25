# Changelog

## 0.3.0 (2026-12-24)

Upgrade with `python3 KIT/scripts/kit.py upgrade`. Your steps and models stay as they are; compare them with the new presets if you want the shorter flow.

- **Shorter flow**: tasks without interface changes go plan → implement → integrate. Independent tests run only for high-risk tasks (`when = "risk"`) and must write new counterexamples.
- **`dispatch.py`** starts and continues workers through Orca. It picks the model and account, puts your account selection back, and stops tasks that go in circles or use too much quota. `boot` starts the 5h windows when work begins.
- **Continued workers stay on their account.** Before, returned work silently moved to whichever account was selected.
- **Learned estimates**: the weekly cost of a 5h window and the quota per task size come from real use. The old fixed value of 10 was too low; on ChatGPT Plus we measured about 16.
- **Account picking**: ties go to the account whose week resets first, unstarted accounts no longer jump the queue, accounts without a 5h window work, and `system` is recognised in every state.
- **Config check** rejects wrong values with a readable message, warns about misspelled keys, and runs before `boot` and `start`.
- **Developer steps**: when only you can do something, the coordinator guides you one step at a time. Each step says where to go, what to do, what to look at and what to send back.
- **Handoffs** now say what to run next. `usage.py` tells a worker when to hand over.
- Each dispatch is recorded locally in `.coordination/metrics.jsonl`, with a summary every 10 tasks.

## 0.2.0 (2026-12-23)

First public release.

- `kit.py init` sets up a new project. `kit.py adopt` and `activate` move an existing one over after a handover checklist.
- `kit.py check` validates the configuration, `kit.py upgrade` refreshes the rules and keeps your settings.
- Two presets: `solo` (one subscription, you open the worker sessions) and `author` (several providers and accounts, workers started through Orca).
- `pick_account.py` picks an account by weekly quota. It needs Orca.
- Configuration, tracker and handover checklist in English and Chinese.

Known gaps: the `author` preset has not yet been run end to end on a real task, only its scripts were tested. Windows is not supported.
