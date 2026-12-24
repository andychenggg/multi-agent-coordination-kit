"""Synthetic Orca quota fixtures. Run with: python3 -m unittest discover tests."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from test_kit import DAY, HOUR, KIT, NOW, account


def reading(active=None, current=None, inactive=(), roster=()):
    return {
        "codex": {"activeAccountId": active, "accounts": list(roster),
                  "systemDefault": {"hasAuth": True}},
        "rateLimits": {"codex": current, "inactiveCodexAccounts": list(inactive)},
    }


class QuotaReading(unittest.TestCase):
    def test_reads_file_and_uses_only_read_only_orca_command(self):
        import quota

        result = reading()
        payload = json.dumps({"result": result})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(payload, encoding="utf-8")
            self.assertEqual(quota.load_result(path), result)
            path.write_text('{"result": []}', encoding="utf-8")
            with self.assertRaises(ValueError):
                quota.load_result(path)
        with patch.dict(os.environ, {"ORCA_CLI_COMMAND": "fake-orca"}), patch(
                "quota.subprocess.run", return_value=subprocess.CompletedProcess([], 0, payload, "")
        ) as run:
            self.assertEqual(quota.load_result(), result)
        self.assertEqual(run.call_args.args[0], ["fake-orca", "account", "list", "--json"])

    def test_managed_roster_includes_missing_and_week_only_accounts(self):
        import quota

        current = account("weekly-only", 70, 2, 80)["rateLimits"]
        del current["session"]
        current["planType"] = "plus"
        inactive = account("codex-system-example", 65, 5, 55)
        inactive["rateLimits"]["updatedAt"] = NOW - 30 * 60_000 - 1
        inactive["rateLimits"]["rateLimitResetCredits"] = {
            "availableCount": 2, "nextExpiresAt": NOW + HOUR}
        result = reading("weekly-only", current, [inactive], [
            {"id": "weekly-only"}, {"id": "no-data", "email": "fixture@example.test"}])
        active, accounts = quota.read_accounts(result, "codex", NOW, {})
        by_id = {entry["id"]: entry for entry in accounts}
        self.assertEqual(active, "weekly-only")
        self.assertIsNone(by_id[active]["short"])
        self.assertEqual(by_id[active]["week"], (70, 2 * DAY, True))
        self.assertEqual(by_id[active]["plan"], "plus")
        self.assertAlmostEqual(by_id[active]["urgency"], 2.45)
        self.assertFalse(by_id[active]["missing"])
        self.assertTrue(by_id["no-data"]["missing"])
        self.assertIsNone(by_id["no-data"]["age_min"])
        self.assertEqual(by_id[inactive["accountId"]]["resets"]["availableCount"], 2)
        self.assertTrue(by_id[inactive["accountId"]]["stale"])
        self.assertTrue(quota.is_system(inactive["accountId"]))
        self.assertTrue(quota.is_system(None))
        self.assertTrue(quota.is_system("system"))
        self.assertFalse(quota.is_system(active))

    def test_antigravity_reports_the_selected_account_and_uses_its_windows(self):
        import quota

        result = {"antigravity": {"activeAccountId": "running", "selectedAccountId": "selected"},
                  "rateLimits": {"antigravityAccounts": [account("running", 60, 2, 70),
                                                        account("selected", 80, 3, 75)]}}
        selected, accounts = quota.read_accounts(result, "antigravity", NOW, {})
        self.assertEqual(selected, "selected")
        self.assertEqual(accounts[0]["short"], (70, 3 * HOUR, True))
        self.assertEqual(accounts[1]["week"], (80, 3 * DAY, True))

    def test_claude_can_read_its_active_window_for_worker_usage(self):
        import quota

        result = {"claude": {"activeAccountId": None}, "rateLimits": {
            "claude": account("system", 60, 2, 23)["rateLimits"]}}
        active, accounts = quota.read_accounts(result, "claude", NOW, {})
        self.assertEqual(active, "system")
        self.assertEqual(accounts[0]["short"], (23, 3 * HOUR, True))

    def test_pool_urgency_uses_percent_time_left_and_skips_missing_data(self):
        import quota

        result = reading("A", account("A", 60, 1, 80)["rateLimits"],
                         [account("B", 20, 3, 80)], [{"id": "C"}])
        _, accounts = quota.read_accounts(result, "codex", NOW, {})
        self.assertAlmostEqual(quota.pool_urgency(accounts), 80 / (400 / 7))
        self.assertEqual(quota.pool_urgency([]), 0)

    def test_quota_library_is_managed_by_the_installer(self):
        import kit

        self.assertEqual(kit.MANAGED["scripts/quota.py"], ".coordination/quota.py")


class QuotaLearning(unittest.TestCase):
    def setUp(self):
        import quota

        self.quota = quota
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"COORDINATION_KIT_HOME": str(self.home)}))
        self.config = self.home / ".coordination/config.toml"
        self.config.parent.mkdir()
        self.project = str(self.home)
        self.state = self.home / "quota.json"

    def observe(self, short, week, *, name="fixture-a-full-id", agent="codex", plan="plus",
                time=NOW, short_reset=NOW + 3 * HOUR, week_reset=NOW + 2 * DAY):
        limits = account(name, 100 - week, 2, 100 - short)["rateLimits"]
        limits.update(updatedAt=time, planType=plan, email="fixture@example.test", token="fixture-secret")
        limits["session"]["resetsAt"] = short_reset
        limits["weekly"]["resetsAt"] = week_reset
        if agent == "codex":
            result = reading(name, limits)
        else:
            result = {agent: {"activeAccountId": name}, "rateLimits": {
                "antigravityAccounts": [{"accountId": name, "rateLimits": limits}]}}
        return self.quota.observe(result, time)

    def coefficient(self, agent="codex", plan="plus"):
        return self.quota.weekly_coefficient(self.quota.load_settings(self.config), agent, plan)

    def percentages(self, agent="codex", plan="plus"):
        return self.quota.task_percentages(self.quota.load_settings(self.config), agent, plan)

    def test_coefficient_uses_sums_and_applies_first_estimate_inside_margin(self):
        self.observe(0, 0)
        self.observe(40, 3, time=NOW + 60_000)
        self.observe(99, 14, time=NOW + 120_000)
        self.assertEqual(self.coefficient(), 16)
        changes = self.observe(100, 15, time=NOW + 180_000)
        self.assertEqual(self.coefficient(), 15)
        self.assertEqual(len(changes), 1)
        self.assertIn("codex/plus", changes[0])
        stored = self.state.read_text(encoding="utf-8")
        self.assertIn("fixture-", stored)
        for private in ("fixture-a-full-id", "fixture@example.test", "fixture-secret"):
            self.assertNotIn(private, stored)

    def test_requires_both_resets_to_match_and_keeps_product_plans_separate(self):
        self.observe(0, 0)
        self.observe(100, 30, time=NOW + 60_000, short_reset=NOW + 4 * HOUR)
        self.observe(0, 0, time=NOW + 120_000, short_reset=NOW + 4 * HOUR)
        self.observe(100, 30, time=NOW + 180_000, short_reset=NOW + 4 * HOUR,
                     week_reset=NOW + 3 * DAY)
        self.assertEqual(self.coefficient(), 16)
        for agent, plan, weekly in (("codex", "pro", 10), ("antigravity", "plus", 25)):
            self.observe(0, 0, agent=agent, plan=plan)
            self.observe(100, weekly, agent=agent, plan=plan, time=NOW + 60_000,
                         short_reset=NOW + 3 * HOUR + 120_000,
                         week_reset=NOW + 2 * DAY - 120_000)
        self.assertEqual(self.coefficient("codex", "pro"), 10)
        self.assertEqual(self.coefficient("antigravity"), 25)
        self.assertEqual(self.coefficient(), 16)

    def test_coefficient_changes_beyond_twenty_percent_and_evicts_old_deltas(self):
        def sample(number, weekly):
            kwargs = {"name": f"sample{number:02}-full-id"}
            self.observe(0, 0, time=NOW + number * 120_000, **kwargs)
            return self.observe(100, weekly, time=NOW + number * 120_000 + 60_000, **kwargs)

        sample(0, 20)
        self.assertEqual(sample(1, 28), [])  # 24 is exactly 20% above 20.
        self.assertEqual(self.coefficient(), 20)
        changes = sample(2, 32)
        self.assertEqual(len(changes), 1)
        self.assertEqual(self.coefficient(), 30)  # Only 28 and 32 are recent.
        self.config.write_text("[accounts]\nweekly_per_5h_window = 9\n", encoding="utf-8")
        self.assertEqual(self.coefficient(), 9)

    def test_task_p75_prefers_project_then_combines_projects_then_uses_defaults(self):
        record = self.quota.record_task
        for value in range(21, 30):
            record("codex", "plus", "small", value, self.project)
        self.assertEqual(self.percentages()["small"], 15)
        record("codex", "plus", "small", 30, "another-project")
        self.assertEqual(self.percentages()["small"], 28)
        for _ in range(10):
            record("codex", "plus", "small", 39, "another-project")
        self.assertEqual(self.percentages()["small"], 39)
        record("codex", "plus", "small", 12, self.project)
        self.assertEqual(self.percentages()["small"], 27)
        self.assertEqual(self.percentages("codex", "pro"), {"small": 15, "medium": 40, "large": 75})
        self.assertEqual(self.percentages("antigravity")["small"], 15)

    def test_task_percentages_order_and_cap_while_respecting_fixed_sizes(self):
        for _ in range(10):
            self.quota.record_task("codex", "plus", "small", 110, self.project)
            self.quota.record_task("codex", "plus", "large", 10, self.project)
        self.assertEqual(self.percentages(), {"small": 40, "medium": 40, "large": 40})
        for _ in range(30):
            self.quota.record_task("codex", "plus", "large", 120, self.project)
        self.assertEqual(self.percentages()["large"], 100)
        self.config.write_text('language = "zh"\n[accounts.task_5h_percent]\nmedium = 45\n',
                               encoding="utf-8")
        self.assertEqual(self.percentages(), {"small": 45, "medium": 45, "large": 100})
        self.assertEqual(self.quota.load_settings(self.config)["language"], "zh")

    def test_corruption_is_backed_up_and_concurrent_writes_are_retained(self):
        for content in ("broken JSON", '{"tasks": []}'):
            self.state.write_text(content, encoding="utf-8")
            self.assertEqual(self.coefficient(), 16)
        backups = list(self.home.glob("quota.json.corrupt-*"))
        self.assertCountEqual([path.read_text() for path in backups], ["broken JSON", '{"tasks": []}'])
        with ThreadPoolExecutor(max_workers=5) as pool:
            outcomes = [pool.submit(self.quota.record_task, "codex", "plus", "medium", 48, self.project)
                        for _ in range(10)]
            for outcome in outcomes:
                outcome.result()
        self.assertEqual(self.percentages()["medium"], 48)

    def test_fixed_zero_use_reset_is_detected_as_started(self):
        self.observe(0, 0, short_reset=NOW + 5 * HOUR, week_reset=NOW + 7 * DAY)
        later = NOW + 120_000
        self.observe(0, 0, time=later, short_reset=NOW + 5 * HOUR, week_reset=later + 7 * DAY)
        limits = account("fixture-a-full-id", 100, 7, 100)["rateLimits"]
        limits.update(updatedAt=later, planType="plus")
        limits["session"]["resetsAt"] = NOW + 5 * HOUR
        limits["weekly"]["resetsAt"] = later + 7 * DAY
        _, accounts = self.quota.read_accounts(reading("fixture-a-full-id", limits), "codex", later,
                                              self.quota.load_settings(self.config))
        self.assertTrue(accounts[0]["short"][2])
        self.assertFalse(accounts[0]["week"][2])
