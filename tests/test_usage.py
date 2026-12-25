import contextlib
import importlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
PRIVATE_TEXT = "conversation content that must stay in the log"


def codex_tokens(tokens, window=400_000, used=None, minutes=300):
    return {"type": "event_msg", "payload": {
        "type": "token_count",
        "info": {"last_token_usage": {"input_tokens": tokens}, "model_context_window": window,
                 "total_token_usage": {"input_tokens": 900_000}},
        "rate_limits": {"primary": {"window_minutes": 10_080, "used_percent": 100},
                        "secondary": {"window_minutes": minutes, "used_percent": used}},
    }}


def quota_result(agent, used=None):
    now = int(time.time() * 1000)
    reading = {"updatedAt": now,
               "weekly": {"windowMinutes": 10_080, "usedPercent": 99, "resetsAt": now + 8_000_000}}
    if used is not None:
        reading["session"] = {"windowMinutes": 300, "usedPercent": used, "resetsAt": now + 8_000_000}
    return {agent: {"activeAccountId": "worker-account"}, "rateLimits": {agent: reading}}


class UsageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.worktree = self.home / "worktree"
        self.config = self.worktree / ".coordination/config.toml"
        self.config.parent.mkdir(parents=True)
        self.config.write_text('language = "en"\n')
        self.codex_home = self.home / "custom-codex"
        self.env = {**os.environ, "HOME": str(self.home), "CODEX_HOME": str(self.codex_home),
                    "COORDINATION_KIT_HOME": str(self.home / "learning"),
                    "ORCA_CLI_COMMAND": str(self.home / "unavailable-orca")}
        self.env.pop("PYTHONPYCACHEPREFIX", None)
        self.env["PYTHONDONTWRITEBYTECODE"] = "1"

    def log(self, relative, rows, *, age=0):
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(row if isinstance(row, str) else json.dumps(row) for row in rows) + "\n")
        modified = time.time() - age
        os.utime(path, (modified, modified))
        return path

    def codex(self, rows, *, name="current", cwd=None, age=0, root="custom-codex"):
        meta = {"type": "session_meta", "payload": {"cwd": str(cwd or self.worktree)}}
        return self.log(f"{root}/sessions/2026/12/24/rollout-{name}.jsonl", [meta, *rows], age=age)

    def claude(self, *usages):
        return self.log(".claude/projects/worktree/session.jsonl", [
            {"type": "assistant", "cwd": str(self.worktree),
             "message": {"role": "assistant", "usage": usage, "content": PRIVATE_TEXT}}
            for usage in usages
        ])

    def antigravity(self, **fields):
        return self.log(".gemini/antigravity-cli/brain/session/.system_generated/logs/transcript.jsonl", [
            {"type": "model", "input_tokens": 100_000, "cache_read_tokens": 100_000,
             "content": PRIVATE_TEXT, **fields}
        ])

    def assert_output(self, output, status):
        self.assertEqual(len(output), 2, output)
        self.assertEqual(output[0], status, output)
        self.assertTrue(output[1], output)
        self.assertNotIn(PRIVATE_TEXT, output[1])
        return output[1]

    def run_cli(self, status, script=SCRIPTS / "usage.py"):
        run = subprocess.run([sys.executable, str(script)], cwd=self.worktree,
                             env=self.env, capture_output=True, text=True, timeout=3)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stderr, "")
        return self.assert_output(run.stdout.splitlines(), status)

    def run_with_quota(self, status, result=None, side_effect=None):
        with patch.object(sys, "path", [str(SCRIPTS), *sys.path]):
            usage = importlib.import_module("usage")
        output = io.StringIO()
        previous = Path.cwd()
        try:
            os.chdir(self.worktree)
            with (patch.dict(os.environ, self.env, clear=True),
                  patch.object(usage.quota, "load_result", return_value=result, side_effect=side_effect) as load,
                  contextlib.redirect_stdout(output)):
                self.assertEqual(usage.main(), 0)
                load.assert_called_once()
        finally:
            os.chdir(previous)
        return self.assert_output(output.getvalue().splitlines(), status)

    def test_codex_uses_last_request_in_newest_session_for_exact_worktree(self):
        self.codex([codex_tokens(400_000)], name="old", age=30)
        self.codex([codex_tokens(400_000)], name="other", cwd=self.worktree.with_name("worktree-other"))
        changed = {"type": "turn_context", "payload": {"cwd": str(self.worktree)}}
        self.codex([codex_tokens(400_000), changed, codex_tokens(199_999, used=20),
                    "{bad json", "[]", '{"type":"event_msg","payload":[]}',
                    {"type": "event_msg", "payload": {"type": "token_count", "info": None}}],
                   cwd=self.home / "former-directory", age=10)
        reason = self.run_cli("CONTINUE")
        self.assertIn("199999", reason.replace(",", ""))

    def test_newest_matching_session_without_usage_does_not_reuse_old_request(self):
        self.codex([codex_tokens(400_000)], name="old", age=30)
        self.codex([])
        self.assertIn("context", self.run_cli("CONTINUE").lower())

    def test_malformed_cwd_does_not_abort_session_search(self):
        self.codex([codex_tokens(200_000, used=0)], age=30)
        self.codex([codex_tokens(400_000)], name="malformed", cwd="/invalid\x00directory")
        self.run_cli("HANDOFF")

    def test_codex_reads_tail_with_initial_session_directory(self):
        self.env.pop("CODEX_HOME")
        self.codex([{"type": "response_item", "payload": {"text": PRIVATE_TEXT * 200_000}},
                    codex_tokens(200_000, used=10)], root=".codex")
        self.run_cli("HANDOFF")

    def test_codex_context_boundaries(self):
        for tokens, window, expected in (
            (199_999, 400_000, "CONTINUE"), (200_000, 400_000, "HANDOFF"),
            (74_999, 100_000, "CONTINUE"), (75_000, 100_000, "HANDOFF"),
            (89_999, 100_000, "HANDOFF"), (90_000, 100_000, "STOP"),
        ):
            with self.subTest(tokens=tokens, window=window):
                self.codex([codex_tokens(tokens, window, used=0)])
                self.run_cli(expected)

    def test_codex_uses_same_events_five_hour_quota_with_strict_stop_boundary(self):
        for used, expected in ((84.99, "CONTINUE"), (85, "HANDOFF"), (95, "HANDOFF"),
                               (95.01, "STOP")):
            with self.subTest(used=used):
                self.codex([codex_tokens(10, used=100), codex_tokens(10, used=used)])
                self.assertIn("5h", self.run_cli(expected))

    def test_non_five_hour_window_is_ignored(self):
        self.codex([codex_tokens(10, used=100, minutes=1_440)])
        self.run_cli("CONTINUE")

    def test_no_data_explains_missing_logs_and_reminds_worker_in_chinese(self):
        self.config.write_text('language = "zh"\n')
        reason = self.run_cli("CONTINUE")
        for word in ("日志", "提交", "交接"):
            self.assertIn(word, reason)

    def test_claude_sums_input_and_both_cache_counts(self):
        self.claude({"input_tokens": 200_000}, {"input_tokens": 20_000,
                    "cache_read_input_tokens": 140_000, "cache_creation_input_tokens": 40_000})
        reason = self.run_with_quota("HANDOFF", quota_result("claude"))
        self.assertIn("200000", reason.replace(",", ""))
        self.assertIn("window", reason)

    def test_claude_uses_five_hour_quota_from_quota_library(self):
        self.codex([codex_tokens(10, used=10)], age=30)
        self.claude({"input_tokens": 10})
        self.assertIn("5h", self.run_with_quota("STOP", quota_result("claude", used=96)))

    def test_antigravity_adds_cache_tokens_when_cwd_is_explicit(self):
        self.antigravity(cwd=str(self.worktree))
        self.assertIn("200000", self.run_with_quota("HANDOFF", quota_result("antigravity")).replace(",", ""))

    def test_antigravity_does_not_infer_cwd_from_conversation_or_tool_paths(self):
        self.antigravity(content=str(self.worktree),
                         tool_calls=[{"name": "view_file", "args": {"Path": str(self.worktree)}}])
        self.assertIn("logs", self.run_cli("CONTINUE"))

    def test_quota_lookup_is_read_only_even_with_a_corrupt_learned_state(self):
        self.claude({"input_tokens": 10})
        learning = Path(self.env["COORDINATION_KIT_HOME"])
        learning.mkdir()
        state = learning / "quota.json"
        state.write_text("not json")
        self.run_with_quota("CONTINUE", quota_result("claude"))
        self.assertEqual(list(learning.iterdir()), [state])
        self.assertEqual(state.read_text(), "not json")

    def test_installed_script_does_not_create_bytecode_in_project(self):
        installed = self.config.parent
        for name in ("usage.py", "quota.py"):
            shutil.copyfile(SCRIPTS / name, installed / name)
        self.env.pop("PYTHONDONTWRITEBYTECODE")
        self.run_cli("CONTINUE", installed / "usage.py")
        self.assertEqual({path.name for path in installed.iterdir()}, {"config.toml", "usage.py", "quota.py"})

    def test_slow_quota_lookup_falls_back_within_two_seconds(self):
        self.claude({"input_tokens": 10})
        start = time.monotonic()
        reason = self.run_with_quota("CONTINUE", side_effect=lambda: time.sleep(3))
        self.assertLess(time.monotonic() - start, 2)
        self.assertIn("5h", reason)
        self.assertIn("handoff", reason)


if __name__ == "__main__":
    unittest.main()
