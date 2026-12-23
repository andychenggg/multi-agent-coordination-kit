"""Run with: python3 -m unittest discover tests"""
import json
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
                self.assertEqual(kit.config_errors(config), [])
                self.assertEqual(config["kit_version"], kit.VERSION)
                self.assertEqual(config["language"], language)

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
            self.assertEqual(len(kit.config_errors(config)), 1)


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
