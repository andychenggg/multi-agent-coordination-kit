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


if __name__ == "__main__":
    unittest.main()
