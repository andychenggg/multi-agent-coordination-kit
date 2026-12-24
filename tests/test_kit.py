"""Run with: python3 -m unittest discover tests"""
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT / "scripts"))
sys.dont_write_bytecode = True
import kit  # noqa: E402

NOW, HOUR, DAY = 1_800_000_000_000, 3_600_000, 86_400_000


def preset(language, name):
    return tomllib.loads((KIT / f"presets/{language}/{name}.toml").read_text(encoding="utf-8"))


def account(name, week_left, days, short_left):
    return {"accountId": name, "rateLimits": {
        "updatedAt": NOW,
        "session": {"usedPercent": 100 - short_left, "windowMinutes": 300,
                    "resetsAt": NOW + 3 * HOUR},
        "weekly": {"usedPercent": 100 - week_left, "windowMinutes": 10080,
                   "resetsAt": NOW + days * DAY}}}


class Presets(unittest.TestCase):
    def test_valid(self):
        for language in kit.LANGUAGES:
            for name in ("author", "solo"):
                config = preset(language, name)
                self.assertEqual(kit.check(config), ([], []))
                self.assertEqual(config["kit_version"], "0.3.0")
                self.assertEqual(config["language"], language)
                self.assertEqual(config["limits"]["max_task_fix_rounds"], 6)
                self.assertEqual(config["limits"]["max_task_quota_ratio"], 3.0)

    def test_languages_have_the_same_settings(self):
        for name in ("author", "solo"):
            configs = [preset(language, name) for language in kit.LANGUAGES]
            for config in configs:
                del config["language"]
                for step in config["steps"]:
                    del step["does"]
            self.assertEqual(configs[0], configs[1])

    def test_rejected_configs(self):
        second = preset("en", "author")
        second["coordinator"] = [second["coordinator"]] * 2
        two_fallbacks = preset("en", "author")
        two_fallbacks["coordinator"]["fallback"] = [{}, {}]
        no_orca = preset("en", "author")
        no_orca["dispatcher"] = "manual"
        for config in (second, two_fallbacks, no_orca):
            self.assertEqual(len(kit.check(config)[0]), 1)

    def test_author_workflow_and_auto_learned_settings(self):
        config = preset("en", "author")
        steps = {step["id"]: step for step in config["steps"]}
        self.assertEqual(list(steps), ["plan", "ui_design", "implement", "risk_test",
                                       "ui_test", "integrate"])
        self.assertEqual([steps[step]["when"] for step in steps],
                         ["always", "ui", "always", "risk", "ui", "always"])
        self.assertEqual(steps["risk_test"]["models"], [
            {"agent": "antigravity", "model": "gemini-4-neon", "effort": "high"},
            {"agent": "codex", "model": "gpt-6.2-sol", "effort": "high"},
        ])
        self.assertEqual(steps["implement"]["small_task_model"],
                         {"agent": "antigravity", "model": "gemini-4-neon", "effort": "medium"})
        accounts = config["accounts"]
        self.assertNotIn("weekly_per_5h_window", accounts)
        self.assertNotIn("task_5h_percent", accounts)
        self.assertEqual(accounts["wake_unused_at"], 0.80)
        self.assertIs(accounts["ignore_5h"], False)
        self.assertEqual(accounts["warmup"], {
            "codex": {"model": "gpt-6-luna", "effort": "low"},
            "antigravity": {"model": "gemini-helium", "effort": "low"},
        })


class Installation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = {**os.environ, "HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root),
                    "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        self.run_command("git", "init", "-q")
        self.run_command("git", "-c", "user.name=Test", "-c", "user.email=test@example.test",
                         "commit", "-q", "--allow-empty", "-m", "init")

    def run_command(self, *args, cwd=None):
        run = subprocess.run(args, cwd=cwd or self.root, env=self.env, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
        return run.stdout

    def test_init_and_check_install_both_presets(self):
        for name in ("author", "solo"):
            for language in kit.LANGUAGES:
                with self.subTest(preset=name, language=language):
                    project = self.root / f"{name}-{language}"
                    self.run_command("git", "init", "-q", str(project))
                    self.run_command("git", "-c", "user.name=Test", "-c", "user.email=test@example.test",
                                     "commit", "-q", "--allow-empty", "-m", "init", cwd=project)
                    script = KIT / "scripts/kit.py"
                    self.run_command(sys.executable, script, "init", "--preset", name, "--lang", language,
                                     cwd=project)
                    self.run_command(sys.executable, script, "check", cwd=project)
                    self.run_command(sys.executable, ".coordination/check_config.py", cwd=project)
                    self.run_command("git", "check-ignore", ".coordination/metrics.jsonl",
                                     ".coordination/workers.json", ".coordination/usage.lock", cwd=project)

    def test_kit_check_prints_warnings_and_succeeds(self):
        script = KIT / "scripts/kit.py"
        self.run_command(sys.executable, script, "init", "--preset", "solo", "--lang", "en")
        path = self.root / ".coordination/config.toml"
        path.write_text("unexpected = true\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
        self.assertIn("warning", self.run_command(sys.executable, script, "check"))

    def upgrade(self, config):
        path = self.root / ".coordination/config.toml"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(config.encode("utf-8"))
        script = KIT / "scripts/kit.py"
        out = self.run_command(sys.executable, script, "upgrade")
        self.run_command(sys.executable, script, "check")
        self.run_command(sys.executable, ".coordination/check_config.py")
        return out, path.read_bytes().decode("utf-8")

    def test_upgrade_real_020_author_config(self):
        config = """# An existing 0.2.0 project
kit_version = "0.2.0" # managed by kit.py
language = "en"
state = "active"
dispatcher = "orca"

[project]
integration_branch = "main"
tracker = "docs/old-tracker.md"
handoffs = "docs/handoffs"
worktree_root = "~/worktrees/old-project"

[coordinator]
agent = "claude"
model = "claude-opus-5-6"

[[steps]]
id = "implement"
does = '''
This is literal task text.
'''
run = "worker"
models = [{ agent = "codex", model = "gpt-6.2-sol" }]

[limits]
max_parallel_workers = 3
max_fix_rounds = 2
max_models_per_step = 2

[accounts]
strategy = "weekly_urgency"
  weekly_per_5h_window = 10   # Old weekly quota estimate.
use_system_account = "last"

# Keep this note near the account settings.
[accounts.task_5h_percent]
small = 15
# The estimate tracks typical tasks.
medium = 35
large = 70

# Keep this note near warmup.
[accounts.warmup]
codex = { model = "gpt-6-luna", effort = "low" }
"""
        expected = config.replace('kit_version = "0.2.0"', 'kit_version = "0.3.0"').replace(
            "  weekly_per_5h_window = 10   #", "  #").replace(
            "\n[accounts.task_5h_percent]\nsmall = 15\n", "\n").replace(
            "medium = 35\nlarge = 70\n", "")
        out, migrated = self.upgrade(config.replace("\n", "\r\n"))
        self.assertEqual(migrated, expected.replace("\n", "\r\n"))
        for key in ("weekly_per_5h_window", "task_5h_percent"):
            self.assertEqual(sum(key in line and "learn" in line for line in out.splitlines()), 1)
        repeated, same = self.upgrade(migrated)
        self.assertEqual(same, migrated)
        self.assertNotIn("learn", repeated)

    def test_upgrade_preserves_custom_and_partial_settings(self):
        base = (KIT / "presets/en/solo.toml").read_text(encoding="utf-8").replace("0.3.0", "0.2.0")
        for weekly, percentages in ((11, {"small": 15, "medium": 35, "large": 71}),
                                    (16, {"small": 15, "medium": 35})):
            with self.subTest(weekly=weekly, percentages=percentages):
                config = base + f"weekly_per_5h_window = {weekly} # Work estimate\n"
                config += "[accounts.task_5h_percent]\n"
                config += "".join(f"{size} = {value} # Estimate\n" for size, value in percentages.items())
                out, migrated = self.upgrade(config)
                self.assertEqual(migrated, config.replace("0.2.0", "0.3.0"))
                self.assertNotIn("learn", out)

    def test_upgrade_preserves_quoted_and_inline_defaults_with_manual_hint(self):
        base = (KIT / "presets/zh/solo.toml").read_text(encoding="utf-8")
        base = base[:base.index("[accounts]")].replace("0.3.0", "0.2.0")
        legacy = """'accounts' = { strategy = "current", "weekly_per_5h_window" = 1e1, task_5h_percent = { small = 15.0, medium = 35, large = 70 }, ignore_5h = false } # 保留

"""
        # Top-level assignments must precede any table.
        first_table = base.index("[project]")
        config = base[:first_table] + legacy + base[first_table:]
        out, migrated = self.upgrade(config)
        self.assertEqual(migrated, config.replace("0.2.0", "0.3.0"))
        for key in ("weekly_per_5h_window", "task_5h_percent"):
            self.assertTrue(any(key in line and "手动删除" in line for line in out.splitlines()), out)

    def test_upgrade_preserves_all_defaults_if_one_uses_dotted_keys(self):
        base = (KIT / "presets/en/solo.toml").read_text(encoding="utf-8").replace("0.3.0", "0.2.0")
        config = base + """weekly_per_5h_window = 10
task_5h_percent . 'small' = 15
task_5h_percent . 'medium' = 35 # Estimate
task_5h_percent . 'large' = 70"""
        out, migrated = self.upgrade(config)
        self.assertEqual(migrated, config.replace("0.2.0", "0.3.0"))
        for key in ("weekly_per_5h_window", "task_5h_percent"):
            self.assertTrue(any(key in line and "manually" in line for line in out.splitlines()), out)

    def test_upgrade_rejects_edits_to_multiline_task_text(self):
        base = (KIT / "presets/en/solo.toml").read_text(encoding="utf-8").replace("0.3.0", "0.2.0")
        config = base.replace('does = "Write the code and tests, and make them pass"', """does = '''
[accounts]
weekly_per_5h_window = 10
This is literal task text.
'''""") + "weekly_per_5h_window = 10\n"
        out, migrated = self.upgrade(config)
        self.assertEqual(migrated, config.replace("0.2.0", "0.3.0"))
        self.assertTrue(any("weekly_per_5h_window" in line and "manually" in line
                            for line in out.splitlines()), out)


class PickAccount(unittest.TestCase):
    def pick(self, accounts, *args, active=None):
        data = {"result": {
            "codex": {"activeAccountId": active, "systemDefault": {"hasAuth": True}},
            "rateLimits": {"codex": account("", 90, 1, 100)["rateLimits"],
                           "inactiveCodexAccounts": accounts}}}
        with tempfile.NamedTemporaryFile("w", suffix=".json") as file:
            json.dump(data, file)
            file.flush()
            run = subprocess.run(
                [sys.executable, KIT / "scripts/pick_account.py", "--input", file.name,
                 "--now", str(NOW), *args], capture_output=True, text=True)
        lines = dict(x.split(": ", 1) for x in run.stdout.splitlines()[:3] if ": " in x)
        return run.returncode, lines

    def test_highest_weekly_urgency_first(self):
        accounts = [account("C", 30, 4, 100), account("B", 80, 5, 100), account("A", 40, 1, 100)]
        self.assertEqual(self.pick(accounts)[1]["account"], "A")
        self.assertEqual(self.pick(accounts, "--exclude", "A")[1]["account"], "B")

    def test_5h_quota_only_gates(self):
        accounts = [account("A", 40, 1, 5), account("B", 80, 5, 100)]
        self.assertEqual(self.pick(accounts)[1]["account"], "B")

    def test_keeps_current_when_close(self):
        accounts = [account("X", 50, 3, 100), account("Y", 46, 3, 60)]
        self.assertEqual(self.pick(accounts, "--current", "Y")[1]["account"], "Y")

    def test_system_is_last_and_restored(self):
        self.assertEqual(self.pick([account("A", 40, 1, 0)])[1]["account"], "system")
        _, lines = self.pick([account("A", 40, 1, 100)], active="old")
        self.assertTrue(lines["restore"].endswith("--account system"))


if __name__ == "__main__":
    unittest.main()
