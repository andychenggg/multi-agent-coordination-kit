#!/usr/bin/env python3
"""Pick the account for the next worker from Orca's quota data. Read-only, needs Orca.

Weekly quota decides which account to use, the 5h quota only whether it can be
used right now:

    urgency = weekly quota left % / weekly time left %

Exit codes: 0 picked, 2 cannot read quota or config, 3 no account fits.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HOUR = 3_600_000
DEFAULTS = {
    "switch_margin": 0.20,
    "weekly_per_5h_window": 10,
    "use_system_account": "last",
    "task_5h_percent": {"small": 15, "medium": 35, "large": 70},
}


def fail(message, code=2):
    print(message, file=sys.stderr)
    sys.exit(code)


def load_settings():
    path = Path(__file__).resolve().parent / "config.toml"
    if not path.exists():
        return DEFAULTS
    try:
        import tomllib
    except ModuleNotFoundError:
        fail("pick_account.py needs Python 3.11 or newer")
    accounts = tomllib.loads(path.read_text(encoding="utf-8")).get("accounts", {})
    settings = {**DEFAULTS, **accounts}
    settings["task_5h_percent"] = {
        **DEFAULTS["task_5h_percent"], **accounts.get("task_5h_percent", {})}
    return settings


def load_quota(path):
    if path:
        text = Path(path).read_text(encoding="utf-8")
    else:
        orca = os.environ.get("ORCA_CLI_COMMAND", "orca")
        try:
            run = subprocess.run([orca, "account", "list", "--json"],
                                 capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as error:
            fail(f"cannot run orca: {error}")
        if run.returncode:
            fail(f"orca account list failed: {run.stderr.strip()}")
        text = run.stdout
    try:
        return json.loads(text)["result"]
    except (ValueError, KeyError) as error:
        fail(f"unexpected output from orca account list: {error!r}")


def window(raw, updated_at, now):
    """Return (left %, ms until reset, started) or None when there is no data."""
    if not raw or raw.get("usedPercent") is None:
        return None
    length = raw["windowMinutes"] * 60_000
    resets_at, used = raw.get("resetsAt"), raw["usedPercent"]
    # An unused window is reported as "resets one full window after the reading".
    unused = used == 0 and (
        resets_at is None or abs(resets_at - updated_at - length) < 120_000)
    if unused or (resets_at is not None and resets_at <= now):
        return 100, length, False
    if resets_at is None:
        return None
    return 100 - used, resets_at - now, True


def read_accounts(result, agent, now, settings):
    limits = result["rateLimits"]
    if agent == "codex":
        active = result["codex"].get("activeAccountId") or "system"
        raw = [(active, limits.get("codex"))]
        raw += [(a.get("accountId") or "system", a.get("rateLimits"))
                for a in limits.get("inactiveCodexAccounts") or []]
    else:
        active = result["antigravity"].get("activeAccountId")
        raw = [(a["accountId"], a.get("rateLimits"))
               for a in limits.get("antigravityAccounts") or []]
    accounts = []
    for account_id, data in raw:
        data = data or {}
        updated_at = data.get("updatedAt") or 0
        short = window(data.get("session"), updated_at, now)
        week = window(data.get("weekly"), updated_at, now)
        account = {"id": account_id, "short": short, "week": week,
                   "age_min": round((now - updated_at) / 60_000)}
        if short and week:
            length = data["weekly"]["windowMinutes"] * 60_000
            account["urgency"] = week[0] / (week[1] / length * 100)
            # What the 5h limit still lets this account burn before the weekly reset.
            windows = week[1] / (data["session"]["windowMinutes"] * 60_000)
            account["wasting"] = week[0] > windows * settings["weekly_per_5h_window"]
        accounts.append(account)
    return active, accounts


def usable(account, need, settings):
    if "urgency" not in account:
        return False
    weekly_need = need * settings["weekly_per_5h_window"] / 100
    return account["short"][0] >= need and account["week"][0] >= weekly_need


def pick(accounts, size, current, exclude, settings):
    need = settings["task_5h_percent"][size]
    fits = [a for a in accounts
            if a["id"] not in exclude and usable(a, need, settings)]
    system = [a for a in fits if a["id"] == "system"]
    if settings["use_system_account"] != "any":
        fits = [a for a in fits if a["id"] != "system"]
        if not fits and settings["use_system_account"] == "last":
            fits = system
    if not fits:
        return None
    fits.sort(key=lambda a: -a["urgency"])
    # Accounts this close to the most urgent one count as equal.
    floor = fits[0]["urgency"] / (1 + settings["switch_margin"])
    close = [a for a in fits if a["urgency"] >= floor]
    for account in close:
        if account["id"] == current:
            return account
    if size == "large":
        return max(close, key=lambda a: a["short"][0])
    if size == "small":
        return min(close, key=lambda a: a["short"][0])
    return close[0]


def show(accounts):
    print(f"{'account':<10}{'urgency':>8}{'week left':>11}{'resets':>9}"
          f"{'5h left':>9}{'resets':>9}{'read':>7}")
    for a in sorted(accounts, key=lambda a: -a.get("urgency", -1)):
        if "urgency" not in a:
            print(f"{a['id'][:8]:<10}  no quota data")
            continue
        week, short = a["week"], a["short"]
        week_reset = f"{week[1] / HOUR / 24:.1f}d" if week[2] else "unused"
        short_reset = f"{short[1] / HOUR:.1f}h" if short[2] else "unused"
        note = "  cannot be used up before the reset" if a["wasting"] else ""
        print(f"{a['id'][:8]:<10}{a['urgency']:>8.2f}{week[0]:>10}%{week_reset:>9}"
              f"{short[0]:>8}%{short_reset:>9}{a['age_min']:>6}m{note}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--agent", choices=["codex", "antigravity"], default="codex")
    parser.add_argument("--size", choices=["small", "medium", "large"], default="medium")
    parser.add_argument("--current", help="account that did the previous, related task")
    parser.add_argument("--exclude", action="append", default=[],
                        help="account that already has a running worker (repeatable)")
    parser.add_argument("--list", action="store_true", help="only show the quota table")
    parser.add_argument("--input", help="read saved `orca account list --json` output")
    parser.add_argument("--now", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()

    settings = load_settings()
    result = load_quota(args.input)
    now = args.now or int(time.time() * 1000)
    active, accounts = read_accounts(result, args.agent, now, settings)
    # The table shows short IDs, so accept them as arguments too.
    by_prefix = lambda value: next(
        (a["id"] for a in accounts if value and a["id"].startswith(value)), value)
    if args.list:
        show(accounts)
        return
    exclude = {by_prefix(value) for value in args.exclude}
    choice = pick(accounts, args.size, by_prefix(args.current), exclude, settings)
    if not choice:
        print(f"no {args.agent} account fits a {args.size} task")
        need = settings["task_5h_percent"][args.size]
        waits = [a["short"][1] for a in accounts
                 if "urgency" in a and a["id"] not in exclude and a["short"][2]
                 and a["short"][0] < need
                 and a["week"][0] >= need * settings["weekly_per_5h_window"] / 100]
        if waits:
            print(f"next 5h reset in {min(waits) / HOUR:.1f}h")
        show(accounts)
        sys.exit(3)
    select = f"orca account select --agent {args.agent} --account"
    print(f"account: {choice['id']}")
    print(f"select:  {select} {choice['id']}")
    # `system` is the machine's own sign-in and the normal resting selection. Orca has
    # none for Antigravity, so there the previous account is restored.
    has_system = args.agent == "codex" and (
        result["codex"].get("systemDefault") or {}).get("hasAuth")
    resting = "system" if has_system else active
    if resting:
        print(f"restore: {select} {resting}")
    show(accounts)


if __name__ == "__main__":
    main()
