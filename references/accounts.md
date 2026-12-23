# Account strategy: `weekly_urgency`

[中文](accounts.zh-CN.md)

**Requires [Orca](https://github.com/stablyai/orca)**, which manages the accounts and reports
their quota. Without Orca, use `strategy = "current"`.

Weekly quota decides which account to use. The 5h quota only decides whether it can be
used right now. Accounts change only between tasks.

Before you set this up, check that your provider's terms allow you to use several
accounts this way. With one account, use `strategy = "current"`.

## 1. Pick: whose weekly quota is most likely to go to waste?

First drop the accounts whose 5h quota cannot finish the task. Then:

    urgency = weekly quota left % / weekly time left %

Above 1 the account is being used too slowly, below 1 too fast. Take the highest.

| Account | Weekly left | Resets in | Urgency | Order |
|---|---|---|---|---|
| A | 40% | 1 day | 2.8 | first |
| B | 80% | 5 days | 1.1 | second |
| C | 30% | 4 days | 0.5 | save it |

Do not leave weekly quota for the last day, because the 5h limit caps how fast it can be
used. If a full 5h window takes about 10% of the week, A's 40% needs four windows.
`pick_account.py` marks accounts that can no longer be used up in time.

Among accounts within `switch_margin` of the highest:

- Keep the account that did the previous, related task (`--current`).
- Large tasks go to the account with the most 5h quota left.
- Small tasks go to the one with the least that still fits, to use up leftovers.

## 2. Start: a window begins with its first use

These are habits for the developer and the coordinator. The kit does not automate them.

- **Weekly windows: start early, and stagger them.** An account that has not started
  never resets. With three accounts, start one about every two days, so that one resets
  every two or three days.
- **5h windows: warm up before work.** To work from 9:00 to 14:00, send one small message
  at 6:30. The window resets at 11:30, and the session gets two windows.
- Stagger the warm-ups of several accounts too, so they do not run out together.

`unused` in the table means that the window has not started.

## 3. Switch: per task, not per message

- A new account has to load the context again, which costs quota. Finish a task on the
  account that started it.
- For long tasks, the worker commits and updates its handoff file as it goes. If it hits
  a limit, a new worker on another account continues from there.

## The `system` account (Orca only)

Orca knows two kinds of Codex accounts: the ones you added to it (managed), and `system`,
the account the machine itself is signed in with.

- `system` is used last, only when no managed account fits. Change this with
  `use_system_account`.
- `orca account select` applies to every agent started afterwards. So after each worker
  start, the selection goes back to `system`. Otherwise the next session you open yourself
  would use a worker's account.
- Antigravity has no `system` account. There the previous selection is restored.

## Commands

```text
python3 .coordination/pick_account.py --agent codex --size medium
python3 .coordination/pick_account.py --agent codex --size small --current <id> --exclude <id>
python3 .coordination/pick_account.py --agent antigravity --list
```

The script only reads quota through `orca account list`. It prints the `select` and
`restore` commands and never runs them.
