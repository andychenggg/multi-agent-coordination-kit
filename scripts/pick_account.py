#!/usr/bin/env python3
"""Pick the account for the next worker from Orca's quota data. Never switches accounts.

Exit codes: 0 picked, 2 cannot read quota or config, 3 no account fits.
"""
import argparse
import math
import shlex
import sys
import time

import quota


def _system_policy(settings):
    return settings.get("use_system_account", "last")


def _weekly_need(account, need, settings):
    coefficient = quota.DEFAULT_COEFFICIENT if account["short"] is None else quota.weekly_coefficient(
        settings, account.get("agent", "codex"), account.get("plan"))
    return need * coefficient / 100


def _task_need(account, size, settings):
    return quota.task_percentages(settings, account.get("agent", "codex"), account.get("plan"))[size]


def usable(account, need, settings):
    week, short = account["week"], account["short"]
    return (week is not None and week[0] > 0 and week[0] >= _weekly_need(account, need, settings)
            and (short is None or settings.get("ignore_5h") or (short[0] > 0 and short[0] >= need)))


def pick(accounts, size, current, exclude, settings, allow_unused=False):
    excluded = {quota.selection_id(account_id) for account_id in exclude}
    system_policy = _system_policy(settings)
    fits = [account for account in accounts
            if quota.selection_id(account["id"]) not in excluded
            and (system_policy != "never" or not quota.is_system(account["id"]))
            and usable(account, _task_need(account, size, settings), settings)]
    if not fits:
        return None
    if system_policy == "last":
        managed = [account for account in fits if not quota.is_system(account["id"])]
        fits = managed or fits
    if not allow_unused:
        started = [account for account in fits if account["week"][2]]
        fits = started or fits
    credited = [account for account in fits if (account.get("resets") or {}).get("availableCount", 0) > 0]
    fits = credited or fits
    highest = max(account["urgency"] for account in fits)
    floor = highest * (1 - settings.get("switch_margin", 0.20))
    close = [account for account in fits
             if account["urgency"] >= floor or math.isclose(account["urgency"], floor)]
    if current is not None:
        for account in close:
            if quota.selection_id(account["id"]) == quota.selection_id(current):
                return account
    return min(close, key=lambda account: (account["week"][1], account["id"]))


def _resolve_prefix(value, accounts):
    if not value or any(account["id"] == value for account in accounts):
        return value
    return next((account["id"] for account in accounts if account["id"].startswith(value)), value)


def _credit_notice(account, now, zh):
    credits, week = account["resets"], account["week"]
    if credits["availableCount"] <= 0:
        return
    reasons = []
    if week and week[0] <= 10:
        reasons.append("周额度已用至少 90%" if zh else "90% of weekly quota used or exceeded")
    expiry = credits["nextExpiresAt"]
    if expiry is not None and 0 <= expiry - now < quota.DAY:
        reasons.append("不到 24 小时过期" if zh else "next credit expires within 24h")
    if reasons:
        name = account["id"][:8]
        count = credits["availableCount"]
        prefix = f"提醒：{name} 有 {count} 次可用重置" if zh else f"warning: {name} has {count} reset credit(s)"
        print(f"{prefix} ({', '.join(reasons)})")


def show(accounts, now, settings):
    zh = settings.get("language") == "zh"
    if zh:
        print("账号        紧迫度   周剩余     重置  5h 剩余     重置   读数")
    else:
        print(f"{'account':<10}{'urgency':>8}{'week left':>11}{'resets':>9}"
              f"{'5h left':>9}{'resets':>9}{'read':>7}")
    for account in sorted(accounts, key=lambda a: a["urgency"] if a["urgency"] is not None else -1,
                          reverse=True):
        stale = ("  读数过旧" if zh else "  stale") if account["stale"] else ""
        name = account["id"][:8]
        if account["missing"]:
            missing = "缺少额度读数" if zh else "no quota data"
            print(f"{name:<10}  {missing}{stale}")
            continue
        week, short = account["week"], account["short"]
        unused = "未启动" if zh else "unused"
        week_reset = f"{week[1] / quota.DAY:.1f}d" if week[2] else unused
        short_left, short_reset = "-", "-"
        if short:
            short_left = f"{short[0]}%"
            short_reset = f"{short[1] / quota.HOUR:.1f}h" if short[2] else unused
        age = f"{round(account['age_min'])}m" if account["age_min"] is not None else "-"
        wasting = ""
        if account["wasting"]:
            wasting = "  重置前用不完" if zh else "  cannot be used up before the reset"
        print(f"{name:<10}{account['urgency']:>8.2f}{week[0]:>10}%{week_reset:>9}"
              f"{short_left:>9}{short_reset:>9}{age:>7}{stale}{wasting}")
    for account in accounts:
        _credit_notice(account, now, zh)
    pool = [a for a in accounts if _system_policy(settings) != "never" or not quota.is_system(a["id"])]
    exhaustion = quota.pool_exhaustion_time(pool, now)
    if exhaustion is not None:
        hours = (exhaustion - now) / quota.HOUR
        if zh:
            print(f"预警：按近期用量，所有账号的周额度预计在 {hours:.1f} 小时后耗尽。")
        else:
            print(f"warning: all weekly quotas are projected to run out in {hours:.1f}h at the recent rate")


def _merge_accounts(original, refreshed):
    accounts = {quota.selection_id(account["id"]): account for account in original}
    for new in refreshed:
        key = quota.selection_id(new["id"])
        old = accounts.get(key)
        if old is None or (not new["missing"] and (old["missing"] or
                           (new["updated_at"] or 0) >= (old["updated_at"] or 0))):
            accounts[key] = new
    return list(accounts.values())


def read_for_pick(path, agent, now, settings=None):
    """Read, retry stale quotas once, and return selection, accounts, settings and notices."""
    if settings is None:
        settings = quota.load_settings()
    result = quota.load_result(path)
    read_at = int(time.time() * 1000) if now is None else now
    active, accounts = quota.read_accounts(result, agent, read_at, settings)
    refreshed = None
    if any(account["stale"] for account in accounts):
        try:
            refreshed = quota.load_result(path)
        except (ValueError, OSError):
            pass  # Keep and mark the original readings if the retry fails.
        if now is None:
            read_at = int(time.time() * 1000)
    language = settings.get("language", "en")
    changes = quota.observe(result, read_at, language=language)
    has_new_readings = refreshed is not None and refreshed != result
    if has_new_readings:
        changes += quota.observe(refreshed, read_at, language=language)
    settings = quota.load_settings(settings.get("_config_path"))
    _, accounts = quota.read_accounts(result, agent, read_at, settings)
    if has_new_readings:
        _, refreshed_accounts = quota.read_accounts(refreshed, agent, read_at, settings)
        accounts = _merge_accounts(accounts, refreshed_accounts)
    return active, accounts, settings, changes


def _next_wait(accounts, size, exclude, settings):
    if settings.get("ignore_5h"):
        return None
    waits = []
    for account in accounts:
        if quota.selection_id(account["id"]) in exclude or (
                _system_policy(settings) == "never" and quota.is_system(account["id"])):
            continue
        week, short = account["week"], account["short"]
        if week is None or short is None or not short[2]:
            continue
        need = _task_need(account, size, settings)
        if (short[0] == 0 or short[0] < need) and week[0] > 0 and week[0] >= _weekly_need(account, need, settings):
            waits.append(short[1])
    return min(waits) if waits else None


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--agent", choices=["codex", "antigravity"], default="codex")
    parser.add_argument("--size", choices=["small", "medium", "large"], default="medium")
    parser.add_argument("--current", help="account that did the previous, related task")
    parser.add_argument("--exclude", action="append", default=[],
                        help="account that already has a running worker (repeatable)")
    parser.add_argument("--allow-unused", action="store_true", help="include unused weekly windows in ranking")
    parser.add_argument("--list", action="store_true", help="only show the quota table")
    parser.add_argument("--input", help="read saved `orca account list --json` output")
    parser.add_argument("--now", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()

    settings = {}
    try:
        settings = quota.load_settings()
        active, accounts, settings, changes = read_for_pick(args.input, args.agent, args.now, settings)
    except (ValueError, OSError) as error:
        prefix = "无法读取额度或设置" if settings.get("language") == "zh" else "cannot read quota or config"
        print(f"{prefix}: {error}", file=sys.stderr)
        sys.exit(2)

    now = args.now if args.now is not None else int(time.time() * 1000)
    exit_code = 0
    if not args.list:
        zh = settings["language"] == "zh"
        excluded = {quota.selection_id(_resolve_prefix(value, accounts)) for value in args.exclude}
        current = _resolve_prefix(args.current, accounts)
        choice = pick(accounts, args.size, current, excluded, settings, args.allow_unused)
        if choice:
            select = f"orca account select --agent {args.agent} --account"
            print(f"account: {choice['id']}")
            print(f"select:  {select} {shlex.quote(quota.selection_id(choice['id']))}")
            if active:
                print(f"restore: {select} {shlex.quote(quota.selection_id(active))}")
        else:
            exit_code = 3
            print(f"没有 {args.agent} 账号适合 {args.size} 任务" if zh
                  else f"no {args.agent} account fits a {args.size} task")
            wait = _next_wait(accounts, args.size, excluded, settings)
            if wait is not None:
                hours = wait / quota.HOUR
                print(f"下次 5 小时额度将在 {hours:.1f} 小时后重置" if zh else f"next 5h reset in {hours:.1f}h")
    show(accounts, now, settings)
    for change in changes:
        print(change)
    if exit_code:
        sys.exit(exit_code)


if __name__ == "__main__":
    main()
