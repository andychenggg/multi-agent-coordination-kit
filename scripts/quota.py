"""Read Orca account quotas and learn estimates from local observations."""
import json
import os
import subprocess
from pathlib import Path

MINUTE = 60_000
HOUR = 60 * MINUTE
RESET_TOLERANCE = 2 * MINUTE
DEFAULT_COEFFICIENT = 16
DEFAULT_TASK_PERCENT = {"small": 15, "medium": 40, "large": 75}


def load_result(path=None):
    if path is not None:
        payload = Path(path).read_text(encoding="utf-8")
    else:
        orca = os.environ.get("ORCA_CLI_COMMAND", "orca")
        try:
            run = subprocess.run([orca, "account", "list", "--json"],
                                 capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError(f"cannot run orca: {error}") from error
        if run.returncode:
            raise ValueError(f"orca account list failed: {run.stderr.strip()}")
        payload = run.stdout
    try:
        result = json.loads(payload)["result"]
        if not isinstance(result, dict):
            raise ValueError("result must be an object")
    except (ValueError, KeyError, TypeError) as error:
        raise ValueError(f"unexpected output from orca account list: {error}") from error
    return result


def is_system(account_id):
    return (account_id is None or account_id == "system"
            or account_id.startswith("codex-system-"))


def selection_id(account_id):
    """Orca accepts the system alias even when the quota row has a synthetic ID."""
    return "system" if is_system(account_id) else account_id


def _raw_accounts(result, agent):
    provider = result.get(agent) or {}
    limits = result.get("rateLimits") or {}
    active = provider.get("activeAccountId")
    if agent == "antigravity":
        selected = provider.get("selectedAccountId") or active
        entries = limits.get("antigravityAccounts") or []
    else:
        active = selected = active or "system"
        entries = limits.get(f"inactive{agent.capitalize()}Accounts") or []

    accounts = {}

    def add(account_id, data=None, metadata=None):
        if not account_id:
            return
        key = selection_id(account_id)
        known_id, known_data, known_metadata = accounts.get(key, (account_id, {}, {}))
        if account_id != "system":
            known_id = account_id
        if data and (data.get("updatedAt") or 0) >= (known_data.get("updatedAt") or 0):
            known_data = data
        accounts[key] = known_id, known_data, metadata or known_metadata

    current = limits.get(agent) or {}
    reading_account = (current.get("usageMetadata") or {}).get("readingAccount") or {}
    add(active)
    add(selected)
    add(reading_account.get("accountId") or active, current)
    for entry in entries:
        entry_id = entry.get("accountId")
        add(entry_id or ("system" if agent != "antigravity" else None), entry.get("rateLimits"))
    for entry in provider.get("accounts") or []:
        add(entry.get("id"), metadata=entry)
    return selected, accounts.values()


def _plan(data, metadata):
    value = data.get("planType") or data.get("plan") or metadata.get("planType") or metadata.get("plan")
    return value.strip().lower() if isinstance(value, str) and value.strip() else "unknown"


def _window(raw, updated_at, now_ms):
    """Return (percent left, milliseconds until reset, started), or None."""
    if not raw or raw.get("usedPercent") is None or not raw.get("windowMinutes"):
        return None
    length = raw["windowMinutes"] * MINUTE
    resets_at, used = raw.get("resetsAt"), raw["usedPercent"]
    unused = used == 0 and (
        resets_at is None or (updated_at is not None
                              and abs(resets_at - updated_at - length) <= RESET_TOLERANCE))
    if unused or (resets_at is not None and resets_at <= now_ms):
        return 100, length, False
    if resets_at is None:
        return None
    return 100 - used, resets_at - now_ms, True


def read_accounts(result, agent, now_ms, settings):
    selected, raw_accounts = _raw_accounts(result, agent)
    accounts = []
    for account_id, data, metadata in raw_accounts:
        updated_at = data.get("updatedAt")
        short = _window(data.get("session"), updated_at, now_ms)
        week = _window(data.get("weekly"), updated_at, now_ms)
        time_left = week[1] / (data["weekly"]["windowMinutes"] * MINUTE) * 100 if week else None
        age = (now_ms - updated_at) / MINUTE if updated_at is not None else None
        credits = data.get("rateLimitResetCredits") or {}
        accounts.append({
            "id": account_id, "plan": _plan(data, metadata), "short": short, "week": week,
            "updated_at": updated_at, "week_time_left_percent": time_left,
            "urgency": week[0] / time_left if week else None,
            "age_min": age, "stale": age is not None and age > 30, "missing": week is None,
            "resets": {"availableCount": credits.get("availableCount") or 0,
                       "nextExpiresAt": credits.get("nextExpiresAt")},
        })
    return selected, accounts


def pool_urgency(accounts):
    """Return total weekly quota left divided by total weekly time left, in percent."""
    known = [account for account in accounts if account["week"] is not None]
    time_left = sum(account["week_time_left_percent"] for account in known)
    return sum(account["week"][0] for account in known) / time_left if time_left else 0
