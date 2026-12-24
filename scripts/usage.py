#!/usr/bin/env python3
"""Check a worker's context and five-hour quota without writing state."""
import heapq
import json
import os
import signal
import stat
import sys
import time
import tomllib
from dataclasses import dataclass
from pathlib import Path

# An installed usage check must not create __pycache__ next to quota.py.
if __name__ == "__main__":
    sys.dont_write_bytecode = True

import quota

RECENT_FILES = 6  # per product
HEAD_BYTES = 64 * 1024
TAIL_BYTES = 512 * 1024
TIME_LIMIT = 1.75


@dataclass
class Context:
    tokens: int | None
    window: int | None
    rate_limits: dict | None = None


class DeadlineReached(Exception):
    pass


def _stop_reading(signum, frame):
    raise DeadlineReached


def _object(value):
    return value if isinstance(value, dict) else {}


def _count(value):
    return value if type(value) is int and value >= 0 else None


def _sum_counts(data, required, *extras):
    counts = [_count(data.get(required)), *(_count(data.get(key, 0)) for key in extras)]
    return sum(counts) if None not in counts else None


def _percent(value):
    return value if type(value) in (int, float) and 0 <= value <= 100 else None


def _codex_entry(row):
    payload = _object(row.get("payload"))
    if row.get("type") in ("session_meta", "turn_context"):
        return payload.get("cwd"), None
    if row.get("type") == "event_msg" and payload.get("type") == "token_count":
        info = _object(payload.get("info"))
        last = info.get("last_token_usage")
        if isinstance(last, dict):
            return None, Context(_count(last.get("input_tokens")),
                                 _count(info.get("model_context_window")),
                                 _object(payload.get("rate_limits")))
    return None, None


def _claude_entry(row):
    if row.get("isSidechain") is True:
        return None, None
    message = _object(row.get("message"))
    usage = message.get("usage")
    if isinstance(usage, dict):
        tokens = _sum_counts(usage, "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        window = _count(usage.get("model_context_window", row.get("model_context_window")))
        return row.get("cwd"), Context(tokens, window)
    return row.get("cwd"), None


def _antigravity_entry(row):
    # Some transcript versions have no cwd. Tool paths are not session directories.
    reading = None
    if "input_tokens" in row:
        tokens = _sum_counts(row, "input_tokens", "cache_read_tokens")
        reading = Context(tokens, _count(row.get("model_context_window")))
    return row.get("cwd"), reading


def _rows(data):
    for line in data.splitlines():
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(row, dict):
            yield row


def _read_log(path):
    with path.open("rb") as source:
        size = source.seek(0, os.SEEK_END)
        offset = max(0, size - TAIL_BYTES)
        source.seek(0)
        if not offset:
            return b"", source.read(TAIL_BYTES)
        head = source.read(min(HEAD_BYTES, offset)).rpartition(b"\n")[0]
        source.seek(offset - 1)
        tail = source.read(TAIL_BYTES + 1)
        return head, tail.partition(b"\n")[2]


def _session(path, entry, worktree):
    try:
        head, tail = _read_log(path)
    except OSError:
        return False, None
    cwd = context = None
    for row in _rows(head):
        directory, _ = entry(row)
        if isinstance(directory, str) and os.path.isabs(directory):
            cwd = os.path.normpath(directory)
    for row in _rows(tail):
        directory, reading = entry(row)
        if isinstance(directory, str) and os.path.isabs(directory):
            directory = os.path.normpath(directory)
            if directory != cwd:
                cwd, context = directory, None
        if reading is not None:
            context = reading
    try:
        return cwd is not None and os.path.realpath(cwd) == worktree, context
    except (OSError, ValueError):
        return False, None


def _recent(directory, pattern):
    def files():
        for path in directory.glob(pattern):
            try:
                info = path.stat()
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                yield info.st_mtime_ns, path

    return heapq.nlargest(RECENT_FILES, files())


def _latest(worktree):
    home = Path.home()
    codex = Path(os.environ.get("CODEX_HOME", str(home / ".codex"))).expanduser()
    sources = (
        ("codex", codex / "sessions", "**/rollout-*.jsonl", _codex_entry),
        ("claude", home / ".claude/projects", "*/*.jsonl", _claude_entry),
        ("antigravity", home / ".gemini/antigravity-cli/brain",
         "*/.system_generated/logs/transcript.jsonl", _antigravity_entry),
    )
    logs = [(modified, path, agent, entry)
            for agent, directory, pattern, entry in sources for modified, path in _recent(directory, pattern)]
    for _, path, agent, entry in sorted(logs, reverse=True):
        matches, context = _session(path, entry, worktree)
        if matches:
            return agent, context
    return None, None


def _codex_quota(context):
    limits = context.rate_limits if context else None
    if not limits:
        return None, True
    for name in ("primary", "secondary"):
        window = _object(limits.get(name))
        if window.get("window_minutes") == 300:
            used = _percent(window.get("used_percent"))
            return used, used is None
    return None, False


def _account_quota(agent):
    # load_settings can update the quota lock or quarantine corrupt learning state.
    # read_accounts can calculate window usage without the learning settings.
    try:
        result = quota.load_result()
        selected, accounts = quota.read_accounts(result, agent, time.time_ns() // 1_000_000, {})
        active = _object(result.get(agent)).get("activeAccountId") or selected
        for account in accounts:
            if quota.selection_id(account["id"]) == quota.selection_id(active):
                short = account["short"]
                if short is None:
                    return None, account["missing"]
                used = _percent(100 - short[0])
                return used, used is None
    except (OSError, ValueError, TypeError, AttributeError, KeyError, ArithmeticError, RecursionError):
        pass
    return None, True


def _chinese(worktree):
    try:
        with (Path(worktree) / ".coordination/config.toml").open("rb") as config:
            return tomllib.load(config).get("language") == "zh"
    except (OSError, ValueError, RecursionError):
        return False


def _advice(agent, context, used, missing_quota, timed_out, zh):
    details = []
    tokens = context.tokens if context else None
    window = context.window if context else None
    if agent is None:
        if timed_out:
            details.append("检查日志超时" if zh else "Timed out reading the logs")
        else:
            details.append("找不到当前工作树的会话日志" if zh else "No session logs matched this worktree")
    elif tokens is None:
        details.append("缺少上下文用量" if zh else "Context usage is missing")
    elif not window:
        details.append(f"上下文 {tokens:,} token，缺少窗口大小" if zh else
                       f"Context used {tokens:,} tokens, window size is missing")
    else:
        details.append(f"上下文 {tokens:,}/{window:,} token" if zh else
                       f"Context used {tokens:,}/{window:,} tokens")
    if used is not None:
        details.append(f"5 小时额度已用 {used:g}%" if zh else f"5h quota used {used:g}%")
    elif missing_quota:
        details.append("缺少 5 小时额度读数" if zh else "5h quota reading is missing")

    if (used is not None and used > 95) or (tokens is not None and window and tokens * 10 >= window * 9):
        status, action = "STOP", "请更新交接并停止工作。" if zh else "Update the handoff and stop."
    elif (used is not None and used >= 85) or (
            tokens is not None and (tokens >= 200_000 or (window and tokens * 4 >= window * 3))):
        status, action = "HANDOFF", "请先写完整交接。" if zh else "Complete the handoff now."
    else:
        status, action = "CONTINUE", "请按时提交并更新交接。" if zh else "Commit regularly and update the handoff."
    punctuation = "。" if zh else ". "
    return status, punctuation.join([*details, action])


def main():
    zh = missing_quota = timed_out = False
    agent = context = used = None
    previous = signal.signal(signal.SIGALRM, _stop_reading)
    try:
        signal.setitimer(signal.ITIMER_REAL, TIME_LIMIT)
        worktree = os.getcwd()
        zh = _chinese(worktree)
        agent, context = _latest(worktree)
        if agent:
            missing_quota = True
            used, missing_quota = _codex_quota(context) if agent == "codex" else _account_quota(agent)
    except DeadlineReached:
        timed_out = True
    except (OSError, RuntimeError, ValueError):
        pass
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    print(*_advice(agent, context, used, missing_quota, timed_out, zh), sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
