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
used. If a full 5h window takes about 16% of the week, A's 40% needs two and a half
windows. `pick_account.py` marks accounts that can no longer be used up in time.

The order:

1. Accounts with a quota reset available, to use up their quota before the reset expires.
   The scripts only remind you; they never use a reset.
2. The highest urgency. Accounts within `switch_margin` count as equal: keep the one that
   did the previous, related task (`--current`), otherwise take the one whose week resets first.
3. Accounts whose week has not started, only when no started account fits, or one at a
   fixed interval: 7 days divided by the number of accounts.
4. The `system` account, last.

Accounts without a 5h window are judged by weekly quota alone.

## 2. Boot: start the 5h windows early

A window begins with its first message. If you work on one account for 2.5 hours before
touching the next, the next one also recovers 2.5 hours later. So when work begins, run:

```text
python3 .coordination/dispatch.py boot
```

It sends each account one short message with the cheap model from `[accounts.warmup]`, and
reads the quota again two minutes later to confirm.

- **How it tells whether a window has started**: before the start, the reset time is always
  "reading time + 5 hours" and moves with every reading. After the start it stays fixed,
  even while the usage still shows 0%.
- **It wakes only accounts whose week is already running.** A week that has not started
  does not expire, so those accounts stay in reserve, unless the last week used at least
  `wake_unused_at` of all quota.
- **No 5h reading afterwards**: the account is listed as "unconfirmed", not as failed.

## 3. Learn: the estimates adjust themselves

Providers change their limits without notice, so both estimates come from real use:

| Estimate | How it is learned | Where it is kept |
|---|---|---|
| Weekly quota used by one full 5h window | Differences between two readings of the same account, per product and plan. Recent data only; it changes when it is off by more than 20%, and you are told | Home directory, shared by all projects |
| 5h quota used by a small, medium or large task | The value that three quarters of the last 30 finished tasks stay within | Home directory, per project |

The directory is `~/.multi-agent-coordination-kit`; change it with `COORDINATION_KIT_HOME`.
It holds short account IDs and percentages, no email addresses or tokens, and is never uploaded.

## 4. Switch: per task, not per message

- A new account has to load the context again, which costs quota. Finish a task on the
  account that started it.
- Orca lets a continued worker use whichever account is selected at that moment. So return
  work with `dispatch.py return`: it selects the original account, sends the message and
  puts your previous selection back.
- After a long pause the cache is gone and continuing costs more than starting fresh. Start
  a new session after 1 hour for Claude and 4 hours for the others.
- For long tasks, the worker commits and updates its handoff file as it goes. When quota
  runs short, a new worker on another account continues from there.
- Accounts of one product can offer different models. If a start fails because the account
  lacks the model, `dispatch.py` skips that pair for 7 days.

## The `system` account (Orca only)

Orca knows two kinds of Codex accounts: the ones you added to it (managed), and `system`,
the account the machine itself is signed in with. `system` is used only when no managed
account fits. Change this with `use_system_account`.

`orca account select` applies to every agent started afterwards. So after starting or
continuing a worker, the scripts put back the account that was selected before.

## Commands

```text
python3 .coordination/pick_account.py --agent codex --size medium
python3 .coordination/pick_account.py --agent codex --size small --current <id> --exclude <id>
python3 .coordination/pick_account.py --agent antigravity --list
```

`pick_account.py` only reads quota. It prints the `select` and `restore` commands and never
runs them. `dispatch.py` does switch accounts, and puts the selection back.
