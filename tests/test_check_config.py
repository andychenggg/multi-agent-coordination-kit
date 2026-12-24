import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT / "scripts"))
sys.dont_write_bytecode = True


def author():
    return tomllib.loads((KIT / "presets/en/author.toml").read_text(encoding="utf-8"))


class CheckConfig(unittest.TestCase):
    def check(self, config):
        from check_config import check

        return check(config)

    def test_bad_types_and_missing_tables(self):
        cases = [
            (("kit_version",), None),
            (("language",), []),
            (("state",), False),
            (("dispatcher",), {}),
            (("project",), []),
            (("project", "tracker"), 1),
            (("project", "worktree_root"), "a\0b"),
            (("coordinator",), [{"agent": "claude", "model": "claude-opus"}]),
            (("coordinator", "agent"), False),
            (("coordinator", "model"), ""),
            (("coordinator", "effort"), 2),
            (("coordinator", "count"), 1),
            (("coordinator", "fallback"), [{}, {}]),
            (("coordinator", "fallback", "agent"), 1),
            (("limits",), 1),
            (("accounts",), False),
            (("accounts", "task_5h_percent"), []),
            (("accounts", "warmup"), []),
            (("accounts", "warmup", "codex"), "gpt-6-luna"),
            (("accounts", "warmup", "codex", "model"), 1),
            (("accounts", "warmup", "codex", "effort"), 1),
            (("accounts", "ignore_5h"), 1),
            (("steps",), {}),
            (("steps",), []),
            (("steps", "1"), "ui_design"),
            (("steps", "1", "does"), False),
            (("steps", "1", "count"), True),
            (("steps", "1", "models"), {}),
            (("steps", "1", "models"), [1]),
            (("steps", "1", "models"), ["name"]),
            (("steps", "1", "models"), [{"agent": "codex"}]),
            (("steps", "2", "small_task_model"), []),
            (("steps", "2", "small_task_model"), {"agent": "antigravity", "model": "gemini"}),
        ]
        for path, value in cases:
            with self.subTest(path=path, value=value):
                self.assert_rejected(path, value)
        for table in ("project", "coordinator", "limits", "accounts", "steps"):
            with self.subTest(missing=table):
                config = author()
                del config[table]
                errors, _ = self.check(config)
                self.assertTrue(any(table in error and "missing" in error for error in errors), errors)
        for value in (None, 42, [], "not a table"):
            with self.subTest(config=value):
                errors, _ = self.check(value)
                self.assertTrue(errors)

    def assert_rejected(self, path, value, expected=None):
        config = author()
        parent = config
        for part in path[:-1]:
            parent = parent[int(part)] if isinstance(parent, list) else parent.setdefault(part, {})
        key = path[-1]
        parent[int(key) if isinstance(parent, list) else key] = value
        field = ".".join(path).replace(".1", "[1]").replace(".2", "[2]")
        errors, _ = self.check(config)
        self.assertTrue(any(field in error and (expected is None or expected in error)
                            for error in errors), errors)
        self.assertTrue(all(error.endswith(".") for error in errors))

    def test_number_types_and_bounds(self):
        for path, options in {
            ("limits", "max_parallel_workers"): (True, 0, 1.5),
            ("limits", "max_fix_rounds"): (False, 0),
            ("limits", "max_models_per_step"): (0,),
            ("limits", "max_task_fix_rounds"): (False, 0),
            ("limits", "max_task_quota_ratio"): (True, 0.99, float("inf"), float("nan")),
            ("accounts", "weekly_per_5h_window"): (True, 0, 101, float("-inf"), float("nan")),
            ("accounts", "switch_margin"): (True, -0.01, 1.01, float("nan")),
            ("accounts", "wake_unused_at"): (False, -0.01, 1.01, float("inf")),
            ("accounts", "task_5h_percent", "small"): (True, 0, 101, float("nan")),
        }.items():
            for value in options:
                with self.subTest(path=path, value=value):
                    self.assert_rejected(path, value)

    def test_percentage_order_includes_defaults(self):
        for override in ({"small": 41}, {"medium": 14}, {"medium": 76}, {"large": 39},
                         {"small": 20, "medium": 19, "large": 100}):
            with self.subTest(override=override):
                self.assert_rejected(("accounts", "task_5h_percent"), override, "small")
        config = author()
        config["accounts"]["task_5h_percent"] = {"small": 40, "large": 40}
        self.assertEqual(self.check(config), ([], []))

    def test_unknown_options_and_manual_weekly_strategy(self):
        for path, value in (
            (("language",), "fr"),
            (("state",), "disabled"),
            (("dispatcher",), "unknown"),
            (("steps", "1", "when"), "sometimes"),
            (("steps", "1", "run"), "owner"),
            (("accounts", "use_system_account"), "first"),
            (("accounts", "strategy"), "random"),
        ):
            with self.subTest(path=path):
                self.assert_rejected(path, value)
        config = author()
        config["dispatcher"] = "manual"
        errors, _ = self.check(config)
        self.assertTrue(any("accounts.strategy" in error and "weekly_urgency" in error
                            and "orca" in error for error in errors), errors)

    def test_steps_are_unique_and_use_safe_names(self):
        for name in ("plan", "../escape", "a/b", "a\\b", "two words", ".", "..",
                     "a\0b", "C:drive", "trailing.", 9, []):
            with self.subTest(name=name):
                self.assert_rejected(("steps", "1", "id"), name)

    def test_step_id_accepts_any_name_matching_the_pattern(self):
        for name in ("NUL", "a" * 256, "界面-设计.v2"):
            with self.subTest(name=name):
                config = author()
                config["steps"][1]["id"] = name
                self.assertEqual(self.check(config), ([], []))

    def test_step_count_limits(self):
        self.assert_rejected(("steps", "1", "count"), 0)
        self.assert_rejected(("steps", "1", "count"), 3, "number of models")
        for limit in ("max_parallel_workers", "max_models_per_step"):
            with self.subTest(limit=limit):
                config = author()
                config["limits"][limit] = 1
                config["steps"][1]["count"] = 2
                errors, _ = self.check(config)
                self.assertTrue(any("steps[1].count" in error and limit in error
                                    for error in errors), errors)

    def test_duplicate_active_models_ignore_effort(self):
        config = author()
        step = config["steps"][1]
        step["models"][1] = {**step["models"][0], "effort": "low"}
        self.assertEqual(self.check(config), ([], []))
        step["count"] = 2
        errors, _ = self.check(config)
        self.assertTrue(any("steps[1].models[1]" in error and step["models"][0]["model"] in error
                            for error in errors), errors)

    def test_coordinator_only_steps(self):
        config = author()
        config["steps"][1]["run"] = "coordinator"
        errors, _ = self.check(config)
        self.assertTrue(any("steps[1].models" in error and "coordinator" in error
                            for error in errors), errors)
        config = author()
        config["steps"][-1].update(run="worker", models=config["steps"][1]["models"])
        errors, _ = self.check(config)
        self.assertTrue(any("integrate" in error and "coordinator" in error
                            for error in errors), errors)
        for key, value in (("count", True), ("models", "bad"), ("small_task_model", {})):
            with self.subTest(key=key):
                config = author()
                config["steps"][0][key] = value
                errors, _ = self.check(config)
                self.assertTrue(any(f"steps[0].{key}" in error for error in errors), errors)

    def test_unknown_keys_suggest_closest_spelling(self):
        config = author()
        config["accounts"]["switch_magin"] = 0.20
        config["steps"][1]["models"][0]["efort"] = "high"
        errors, warnings = self.check(config)
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 2)
        self.assertTrue(any("accounts.switch_magin" in warning and "switch_margin" in warning
                            for warning in warnings), warnings)
        self.assertTrue(any("steps[1].models[0].efort" in warning and "effort" in warning
                            for warning in warnings), warnings)

    def test_warnings_do_not_reject_configs(self):
        config = author()
        steps = {step["id"]: step for step in config["steps"]}
        steps["ui_test"]["models"] = [steps["ui_design"]["models"][0]]
        steps["implement"]["count"] = 2
        config["limits"]["max_fix_rounds"] = 4
        config["project"]["worktree_root"] = "./worktrees"
        errors, warnings = self.check(config)
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 5)
        for field in ("models", "ui_design", "implement", "limits.max_fix_rounds",
                      "project.worktree_root"):
            self.assertTrue(any(field in warning for warning in warnings), warnings)
        self.assertTrue(all(warning.endswith(".") for warning in warnings))

    def test_error_language_and_current_value(self):
        config = author()
        config["language"] = "zh"
        config["accounts"]["weekly_per_5h_window"] = 101
        errors, _ = self.check(config)
        self.assertEqual(len(errors), 1)
        self.assertIn("accounts.weekly_per_5h_window", errors[0])
        self.assertIn("101", errors[0])
        self.assertIn("100", errors[0])
        self.assertIn("应", errors[0])
        self.assertTrue(errors[0].endswith("。"))

        config["language"] = ["zh"]
        errors, _ = self.check(config)
        self.assertEqual(len(errors), 2)
        self.assertTrue(all("expected" in error and error.endswith(".") for error in errors))

    def test_optional_quota_errors_suggest_automatic_learning(self):
        for language, hint in (
            ("en", "You can remove this setting to let the script learn automatically."),
            ("zh", "想让脚本自动学习，可以删掉这一项。"),
        ):
            for key, value in (
                ("weekly_per_5h_window", -1),
                ("task_5h_percent", "not a table"),
                ("task_5h_percent", {"small": False}),
                ("task_5h_percent", {"small": 41}),
            ):
                with self.subTest(language=language, key=key, value=value):
                    config = author()
                    config["language"] = language
                    config["accounts"][key] = value
                    errors, _ = self.check(config)
                    self.assertEqual(len(errors), 1)
                    self.assertIn(f"accounts.{key}", errors[0])
                    self.assertTrue(errors[0].endswith(hint), errors)


class StandaloneCheck(unittest.TestCase):
    def test_uses_sibling_config_and_returns_status(self):
        config = (KIT / "presets/en/author.toml").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            coordination = root / ".coordination"
            coordination.mkdir()
            script = shutil.copy(KIT / "scripts/check_config.py", coordination)
            path = coordination / "config.toml"
            for source, status, message in (
                (config, 0, "ok"),
                ('unexpected = true\n' + config, 0, "warning"),
                (config.replace('language = "en"', 'language = "fr"'), 1, "error"),
                ("{", 1, "TOML"),
                (None, 1, "config.toml"),
                (config.replace("~/worktrees/PROJECT", str(root / "worktrees")), 0, "warning"),
            ):
                with self.subTest(status=status, message=message):
                    if source is None:
                        path.unlink()
                    else:
                        path.write_text(source, encoding="utf-8")
                    run = subprocess.run([sys.executable, script], cwd=KIT,
                                         capture_output=True, text=True)
                    self.assertEqual(run.returncode, status, run.stderr + run.stdout)
                    self.assertIn(message, run.stdout)
                    self.assertNotIn("Traceback", run.stderr)
