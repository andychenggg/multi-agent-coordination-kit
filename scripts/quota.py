"""Read Orca account quotas and learn estimates from local observations."""
import fcntl
import json
import math
import os
import re
import subprocess
import tempfile
import time
import tomllib
from contextlib import contextmanager
from pathlib import Path

MINUTE = 60_000
HOUR = 60 * MINUTE
DAY = 24 * HOUR
WEEK = 7 * DAY
WEEKLY_USAGE_RETENTION = WEEK + DAY
RESET_TOLERANCE = 2 * MINUTE
DEFAULT_COEFFICIENT = 16
DEFAULT_TASK_PERCENT = {"small": 15, "medium": 40, "large": 75}
MAX_TASK_SAMPLES = 30
DEFAULTS = {"weekly_per_5h_window": DEFAULT_COEFFICIENT,
            "task_5h_percent": DEFAULT_TASK_PERCENT, "switch_margin": 0.20,
            "use_system_account": "last", "ignore_5h": False, "wake_unused_at": 0.80}
STATE_KEYS = ("readings", "deltas", "coefficients", "tasks")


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
    system_auth = (provider.get("systemDefault") or {}).get("hasAuth")
    if agent == "antigravity":
        selected = provider.get("selectedAccountId") or active
        entries = limits.get("antigravityAccounts") or []
    else:
        active = selected = active or "system"
        entries = limits.get(f"inactive{agent.capitalize()}Accounts") or []

    accounts = {}

    def add(account_id, data=None, metadata=None):
        if not account_id or (agent == "codex" and system_auth is False and is_system(account_id)):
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
    if active != "system" or agent != "codex":
        add(active)
    if selected != active:
        add(selected)
    if current:
        add(reading_account.get("accountId") or active, current)
    for entry in entries:
        entry_id = entry.get("accountId")
        add(entry_id or ("system" if agent != "antigravity" else None), entry.get("rateLimits"))
    for entry in provider.get("accounts") or []:
        add(entry.get("id"), metadata=entry)
    if agent == "codex" and system_auth:
        add("system")
    return selected, accounts.values()


def _plan(data, metadata):
    value = data.get("planType") or data.get("plan") or metadata.get("planType") or metadata.get("plan")
    return _plan_name(value)


def _plan_name(value):
    if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", value.strip()):
        return value.strip().lower()
    return "unknown"


def _bucket(agent, plan):
    return f"{agent}/{_plan_name(plan)}"


def _account_key(account_id):
    return selection_id(account_id)[:8]


def _number(value):
    return type(value) is int or (type(value) is float and math.isfinite(value))


def _valid_window(sample):
    return sample is None or (isinstance(sample, list) and len(sample) == 2
                              and _number(sample[0]) and 0 <= sample[0] <= 100
                              and (sample[1] is None or type(sample[1]) is int))


def _valid_readings(history):
    return isinstance(history, list) and all(
        isinstance(row, list) and len(row) == 3 and type(row[0]) is int
        and all(_valid_window(sample) for sample in row[1:]) for row in history)


def _valid_deltas(deltas):
    return isinstance(deltas, list) and all(
        isinstance(row, list) and len(row) == 3 and type(row[0]) is int
        and all(_number(value) and 0 <= value <= 100 for value in row[1:]) for row in deltas)


def _valid_task_sizes(sizes):
    return isinstance(sizes, dict) and all(
        isinstance(samples, list) and all(_number(value) and 0 <= value <= 100 for value in samples)
        for samples in sizes.values())


def _valid_weekly_record(record):
    if not isinstance(record, dict) or type(record.get("since")) is not int:
        return False
    last, days = record.get("last"), record.get("days")
    return (isinstance(last, list) and len(last) == 3 and type(last[0]) is int
            and _valid_window(last[1:]) and isinstance(days, dict)
            and all(isinstance(entries, list) and all(
                isinstance(row, list) and len(row) == 2 and type(row[0]) is int
                and _number(row[1]) and 0 < row[1] <= 100 for row in entries
            ) for entries in days.values()))


def _valid_state(state):
    if not isinstance(state, dict) or not all(isinstance(state.get(key), dict) for key in STATE_KEYS):
        return False
    weekly = state.get("weekly_usage", {})
    return (all(isinstance(bucket, dict) and all(_valid_readings(rows) for rows in bucket.values())
                for bucket in state["readings"].values())
            and all(_valid_deltas(rows) for rows in state["deltas"].values())
            and all(_number(value) and value >= 0 for value in state["coefficients"].values())
            and all(isinstance(projects, dict) and all(_valid_task_sizes(sizes) for sizes in projects.values())
                    for projects in state["tasks"].values())
            and isinstance(weekly, dict) and all(
                isinstance(accounts, dict) and all(_valid_weekly_record(row) for row in accounts.values())
                for accounts in weekly.values()))


def _trim_task_samples(tasks):
    for projects in tasks.values():
        for sizes in projects.values():
            for samples in sizes.values():
                del samples[:-MAX_TASK_SAMPLES]


@contextmanager
def _learning(write=False):
    home = Path(os.environ.get("COORDINATION_KIT_HOME", "~/.multi-agent-coordination-kit")).expanduser()
    path = home / "quota.json"
    state = {key: {} for key in (*STATE_KEYS, "weekly_usage")}
    if not write and not path.exists():
        yield state
        return
    home.mkdir(parents=True, exist_ok=True)
    with (home / "quota.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if not _valid_state(loaded):
                    raise ValueError("invalid quota state")
                state.update(loaded)
                _trim_task_samples(state["tasks"])
            except ValueError:
                path.replace(path.with_name(f"quota.json.corrupt-{time.time_ns()}"))
        yield state
        if write:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=home, delete=False) as out:
                temporary = Path(out.name)
                try:
                    json.dump(state, out, separators=(",", ":"))
                    out.flush()
                    os.fsync(out.fileno())
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)


def load_settings(config_path=None):
    if config_path is None:
        config_path = Path(__file__).resolve().with_name("config.toml")
        if not config_path.exists():
            config_path = Path.cwd() / ".coordination/config.toml"
    path = Path(config_path).resolve()
    config = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    language = config.get("language", "en")

    def invalid(english, chinese):
        raise ValueError(chinese if language == "zh" else english)

    accounts = config.get("accounts", {})
    if not isinstance(accounts, dict):
        invalid("[accounts] must be a table", "[accounts] 必须是表")
    fixed_sizes = accounts.get("task_5h_percent", {})
    if not isinstance(fixed_sizes, dict):
        invalid("[accounts.task_5h_percent] must be a table", "[accounts.task_5h_percent] 必须是表")
    fixed = [fixed_sizes[size] for size in DEFAULT_TASK_PERCENT if size in fixed_sizes]
    if not all(_number(value) and 0 < value <= 100 for value in fixed) or fixed != sorted(fixed):
        invalid("[accounts.task_5h_percent] must be ordered numbers in (0, 100]",
                "[accounts.task_5h_percent] 必须按从小到大填写 (0, 100] 内的数字")
    settings = {**DEFAULTS, **accounts, "language": language}
    for key in ("weekly_per_5h_window", "switch_margin", "wake_unused_at"):
        value = settings[key]
        upper = 100 if key == "weekly_per_5h_window" else 1
        if not _number(value) or not 0 <= value <= upper or (upper == 100 and value == 0):
            interval = "(0, 100]" if upper == 100 else "[0, 1]"
            invalid(f"[accounts] {key} must be a number in {interval}",
                    f"[accounts] {key} 必须是 {interval} 内的数字")
    if type(settings["ignore_5h"]) is not bool:
        invalid("[accounts] ignore_5h must be true or false", "[accounts] ignore_5h 必须是 true 或 false")
    if settings["use_system_account"] not in ("last", "any", "never"):
        invalid("[accounts] use_system_account must be last, any, or never",
                "[accounts] use_system_account 必须是 last、any 或 never")

    project = path.parent.parent if path.parent.name == ".coordination" else path.parent
    with _learning() as state:
        settings.update(project=str(project), _config_path=path, _learning=state,
                        _coefficient_override=accounts.get("weekly_per_5h_window"),
                        _task_overrides=fixed_sizes)
    settings["task_5h_percent"] = {**DEFAULT_TASK_PERCENT, **fixed_sizes}
    return settings


def weekly_coefficient(settings, agent, plan):
    fixed = settings.get("_coefficient_override", settings.get("weekly_per_5h_window"))
    if fixed is not None:
        return fixed
    return settings.get("_learning", {}).get("coefficients", {}).get(
        _bucket(agent, plan), DEFAULT_COEFFICIENT)


def _project_key(project):
    value = str(project)
    path = Path(value)
    return str(path.resolve()) if path.is_absolute() else value


def task_percentages(settings, agent, plan, project=None):
    fixed = settings.get("_task_overrides", settings.get("task_5h_percent", {}))
    projects = settings.get("_learning", {}).get("tasks", {}).get(_bucket(agent, plan), {})
    local = projects.get(_project_key(project if project is not None else settings.get("project")), {})
    fallback = {**DEFAULT_TASK_PERCENT, **fixed}
    targets = {}
    anchors = {}
    for size in DEFAULT_TASK_PERCENT:
        samples = local.get(size, [])
        if len(samples) < 10:
            samples = [value for sizes in projects.values() for value in sizes.get(size, [])]
        if size in fixed or len(samples) < 10:
            anchors[size] = fallback[size]
        else:
            targets[size] = sorted(samples)[math.ceil(len(samples) * 0.75) - 1]

    sizes = list(DEFAULT_TASK_PERCENT)
    estimates = {}
    lower = 0
    for index, size in enumerate(sizes):
        later = sizes[index + 1:]
        fixed_ceiling = min((fixed[s] for s in later if s in fixed), default=100)
        ceiling = min((anchors[s] for s in later if s in anchors), default=100)
        if size in anchors:
            value = min(anchors[size], fixed_ceiling)
        else:
            value = min(targets[size], ceiling)
        lower = estimates[size] = max(lower, value)
    return estimates


def record_task(agent, plan, size, used_5h_percent, project):
    if size not in DEFAULT_TASK_PERCENT or not _number(used_5h_percent) or used_5h_percent < 0:
        raise ValueError("task usage needs a known size and a nonnegative percentage")
    with _learning(write=True) as state:
        projects = state["tasks"].setdefault(_bucket(agent, plan), {})
        sizes = projects.setdefault(_project_key(project), {})
        samples = sizes.setdefault(size, [])
        samples.append(min(used_5h_percent, 100))
        del samples[:-MAX_TASK_SAMPLES]


def _sample_window(raw):
    pair = [raw.get("usedPercent"), raw.get("resetsAt")] if raw else None
    return pair if _valid_window(pair) else None


def _comparable(before, after, at):
    return (before and after and before[1] and after[1] and at < min(before[1], after[1])
            and abs(after[1] - before[1]) <= RESET_TOLERANCE and after[0] >= before[0])


def _delta(before, after):
    at, short, week = after
    if _comparable(before[1], short, at) and _comparable(before[2], week, at):
        used_short, used_week = short[0] - before[1][0], week[0] - before[2][0]
        if used_short or used_week:
            return [at, used_short, used_week]
    return None


def _coefficient(deltas):
    short = week = 0
    recent = []
    for delta in sorted(deltas, key=lambda item: item[0], reverse=True):
        _, used_short, used_week = delta
        keep = min(used_short, 200 - short)
        short += keep
        # Only the delta crossing the cutoff needs to be prorated.
        week += used_week if keep == used_short else used_week * keep / used_short
        recent.append(delta)
        if short == 200:
            break
    return recent, 100 * week / short if short >= 100 else None


def _prune_weekly_usage(weekly_usage, now_ms):
    cutoff = now_ms - WEEKLY_USAGE_RETENTION
    for accounts in weekly_usage.values():
        for key, record in list(accounts.items()):
            if record["last"][0] < cutoff:
                del accounts[key]
                continue
            for day, entries in list(record["days"].items()):
                recent = [row for row in entries if row[0] >= cutoff]
                if recent:
                    record["days"][day] = recent
                else:
                    del record["days"][day]


def _record_weekly_usage(accounts, key, at, week, window_minutes):
    record = accounts.get(key)
    if record is None:
        accounts[key] = {"since": at, "last": [at, *week], "days": {}}
        return
    last_at, used, resets_at = record["last"]
    if at <= last_at:
        return
    increase = 0
    if _comparable([used, resets_at], week, at):
        increase = week[0] - used
    elif week[1] is not None and at < week[1]:
        expired = resets_at is not None and resets_at <= at
        started = (_number(window_minutes) and window_minutes > 0
                   and last_at < week[1] - window_minutes * MINUTE <= at)
        moved = resets_at is None or week[1] - resets_at > RESET_TOLERANCE
        if moved and (expired or started):
            increase = week[0]
    if increase > 0:
        # Keep observation timestamps inside each UTC day for the rolling cutoff.
        record["days"].setdefault(str(at // DAY), []).append([at, increase])
    record["last"] = [at, *week]


def observe(result, now_ms, *, language="en"):
    """Merge new readings and report changes to learned conversion coefficients."""
    messages = []
    with _learning(write=True) as state:
        weekly_usage = state["weekly_usage"]
        _prune_weekly_usage(weekly_usage, now_ms)
        changed_buckets = set()
        for agent in ("codex", "antigravity", "claude"):
            _, accounts = _raw_accounts(result, agent)
            for account_id, data, metadata in accounts:
                at = data.get("updatedAt")
                if type(at) is not int or not now_ms - WEEKLY_USAGE_RETENTION <= at <= now_ms:
                    continue
                short, week = (_sample_window(data.get(key)) for key in ("session", "weekly"))
                key = _account_key(account_id)
                if week is not None:
                    weekly_accounts = weekly_usage.setdefault(agent, {})
                    _record_weekly_usage(weekly_accounts, key, at, week, data["weekly"].get("windowMinutes"))
                if at < now_ms - DAY or (short is None and week is None):
                    continue
                bucket = _bucket(agent, _plan(data, metadata))
                histories = state["readings"].setdefault(bucket, {})
                history = histories.get(key, [])
                if history and history[-1][0] >= at:
                    continue
                row = [at, short, week]
                delta = _delta(history[-1], row) if history else None
                if delta:
                    state["deltas"].setdefault(bucket, []).append(delta)
                    changed_buckets.add(bucket)
                histories[key] = [previous for previous in history if previous[0] >= at - DAY] + [row]

        for bucket in sorted(changed_buckets):
            state["deltas"][bucket], estimate = _coefficient(state["deltas"][bucket])
            old = state["coefficients"].get(bucket)
            if estimate is None or (old is not None and abs(estimate - old) <= old * 0.20):
                continue
            state["coefficients"][bucket] = estimate
            prior = DEFAULT_COEFFICIENT if old is None else old
            if language == "zh":
                messages.append(f"{bucket} 周额度换算系数已学习：{prior:.1f}% → {estimate:.1f}% / 5 小时窗口。")
            else:
                messages.append(f"Learned weekly coefficient for {bucket}: "
                                f"{prior:.1f}% → {estimate:.1f}% per 5h window.")
    return messages


def _window(raw, updated_at, now_ms, history, index):
    """Return (percent left, milliseconds until reset, started), or None."""
    if not raw or raw.get("usedPercent") is None or not raw.get("windowMinutes"):
        return None
    length = raw["windowMinutes"] * MINUTE
    resets_at, used = raw.get("resetsAt"), raw["usedPercent"]
    unused = used == 0 and (
        resets_at is None or (updated_at is not None
                              and abs(resets_at - updated_at - length) <= RESET_TOLERANCE))
    if unused and resets_at is not None:
        unused = not any(row[0] <= updated_at - RESET_TOLERANCE
                         and row[index] and row[index][1] == resets_at for row in history)
    if unused or (resets_at is not None and resets_at <= now_ms):
        return 100, length, False
    if resets_at is None:
        return None
    return 100 - used, resets_at - now_ms, True


def _weekly_rate(history, data, now_ms):
    latest = data.get("updatedAt")
    week = _sample_window(data.get("weekly"))
    if latest is None or not week or not now_ms - DAY <= latest <= now_ms:
        return None
    for at, _, previous in history:
        if now_ms - DAY <= at < latest and _comparable(previous, week, latest):
            increase = week[0] - previous[0]
            return increase / (latest - at) if increase > 0 else None
    return None


def read_accounts(result, agent, now_ms, settings):
    selected, raw_accounts = _raw_accounts(result, agent)
    accounts = []
    readings = settings.get("_learning", {}).get("readings", {})
    for account_id, data, metadata in raw_accounts:
        updated_at = data.get("updatedAt")
        plan = _plan(data, metadata)
        history = readings.get(_bucket(agent, plan), {}).get(_account_key(account_id), [])
        short = _window(data.get("session"), updated_at, now_ms, history, 1)
        week = _window(data.get("weekly"), updated_at, now_ms, history, 2)
        time_left = week[1] / (data["weekly"]["windowMinutes"] * MINUTE) * 100 if week else None
        age = (now_ms - updated_at) / MINUTE if updated_at is not None else None
        credits = data.get("rateLimitResetCredits") or {}
        wasting = False
        if week and short and not settings.get("ignore_5h"):
            windows = week[1] / (data["session"]["windowMinutes"] * MINUTE)
            wasting = week[0] > windows * weekly_coefficient(settings, agent, plan)
        accounts.append({
            "id": account_id, "agent": agent, "plan": plan, "short": short, "week": week,
            "updated_at": updated_at, "week_time_left_percent": time_left,
            "urgency": week[0] / time_left if week else None,
            "age_min": age, "stale": age is not None and age > 30, "missing": week is None,
            "wasting": wasting, "weekly_rate": _weekly_rate(history, data, now_ms),
            "resets": {"availableCount": credits.get("availableCount") or 0,
                       "nextExpiresAt": credits.get("nextExpiresAt")},
        })
    return selected, accounts


def pool_urgency(accounts):
    """Return total weekly quota left divided by total weekly time left, in percent."""
    known = [account for account in accounts if account["week"] is not None]
    time_left = sum(account["week_time_left_percent"] for account in known)
    return sum(account["week"][0] for account in known) / time_left if time_left else 0


def weekly_usage_share(agent, accounts, now_ms, settings):
    """Return the pool's past seven days of weekly usage as a share of capacity."""
    stored = settings.get("_learning", {}).get("weekly_usage", {}).get(agent, {})
    cutoff = now_ms - WEEK
    current = []
    recorded = 0
    observed = 0
    covered = 0
    count = 0
    for account in accounts:
        count += 1
        week = account["week"]
        if week is not None:
            current.append(100 - week[0])
        history = stored.get(_account_key(account["id"]))
        if history and cutoff <= history["last"][0] <= now_ms:
            observed += 1
            covered += history["since"] <= cutoff
            recorded += sum(points for entries in history["days"].values() for at, points in entries
                            if cutoff <= at <= now_ms)
    if not observed and not current:
        return None
    share = recorded / (100 * count)
    if covered < count and current:
        share = max(share, sum(current) / (100 * len(current)))
    return share


def pool_exhaustion_time(accounts, now_ms):
    """Project when every account will be empty before any weekly reset, if known."""
    empty_at = now_ms
    resets = []
    for account in accounts:
        week, rate = account["week"], account["weekly_rate"]
        if week is None or not week[2] or (week[0] > 0 and not rate):
            return None
        if week[0] > 0:
            empty_at = max(empty_at, account["updated_at"] + week[0] / rate)
        resets.append(now_ms + week[1])
    return empty_at if resets and empty_at < min(resets) else None
