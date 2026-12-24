"""Synthetic Orca quota fixtures. Run with: python3 -m unittest discover tests."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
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

    def usage_share(self, result, now=NOW, agent="codex"):
        settings = self.quota.load_settings(self.config)
        _, accounts = self.quota.read_accounts(result, agent, now, settings)
        return self.quota.weekly_usage_share(agent, accounts, now, settings)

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

    def test_coefficient_only_includes_the_recent_part_of_the_boundary_delta(self):
        self.observe(0, 0, name="sample01")
        self.observe(100, 10, name="sample01", time=NOW + 60_000)
        self.observe(0, 0, name="sample02")
        self.observe(60, 30, name="sample02", time=NOW + 120_000)
        self.observe(0, 0, name="sample03")
        self.observe(60, 30, name="sample03", time=NOW + 180_000)
        self.assertEqual(self.coefficient(), 34)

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

    def test_each_project_and_size_keeps_only_its_latest_thirty_samples(self):
        record = self.quota.record_task
        for _ in range(30):
            record("codex", "plus", "medium", 70, self.project)
        for _ in range(23):
            record("codex", "plus", "medium", 20, self.project)
        record("codex", "plus", "small", 9, self.project)
        record("codex", "plus", "medium", 31, "another-project")
        self.assertEqual(self.percentages()["medium"], 20)
        tasks = json.loads(self.state.read_text())["tasks"]["codex/plus"]
        self.assertEqual(tasks[str(self.home.resolve())], {"medium": [70] * 7 + [20] * 23, "small": [9]})
        self.assertEqual(tasks["another-project"]["medium"], [31])

    def test_legacy_state_keeps_learned_values_and_uses_recent_task_samples(self):
        old_state = {"readings": {}, "deltas": {}, "coefficients": {"codex/plus": 22},
                     "tasks": {"codex/plus": {str(self.home.resolve()): {"medium": [70] * 30 + [20] * 30}}}}
        self.state.write_text(json.dumps(old_state), encoding="utf-8")
        self.assertEqual(self.coefficient(), 22)
        self.assertEqual(self.percentages()["medium"], 20)
        limits = account("fixture-a-full-id", 24, 2, 80)["rateLimits"]
        self.assertEqual(self.usage_share(reading("fixture-a-full-id", limits)), 0.76)
        self.observe(20, 76)
        self.assertEqual(self.coefficient(), 22)
        self.assertEqual(list(self.home.glob("quota.json.corrupt-*")), [])

    def test_weekly_usage_counts_past_5h_resets_and_into_a_new_week(self):
        name = "fixture-a-full-id"
        reset = NOW + 12 * HOUR
        self.observe(70, 20, week_reset=reset)
        self.observe(10, 65, week_reset=reset, short_reset=NOW + 6 * HOUR,
                     time=NOW + HOUR, plan="pro")
        later = reset + HOUR
        for _ in range(2):
            self.observe(5, 7, week_reset=reset + 7 * DAY, short_reset=later + 3 * HOUR, time=later)
        limits = account(name, 93, 7, 95)["rateLimits"]
        limits["updatedAt"] = later
        limits["weekly"]["resetsAt"] = reset + 7 * DAY
        result = reading(name, limits, [account("unused", 100, 7, 100)])
        result["codex"]["systemDefault"]["hasAuth"] = False
        self.assertEqual(self.usage_share(result, later), 0.26)
        result["rateLimits"]["codex"] = None
        self.assertEqual(self.usage_share(result, later), 0.26)

    def test_weekly_usage_counts_a_new_window_that_starts_before_the_old_reset(self):
        name = "fixture-a-full-id"
        self.observe(10, 20)
        self.observe(40, 50, time=NOW + HOUR)
        later = NOW + 2 * HOUR
        self.observe(2, 8, time=later, week_reset=later + 7 * DAY)
        limits = account(name, 92, 7, 98)["rateLimits"]
        limits["updatedAt"] = later
        limits["weekly"]["resetsAt"] = later + 7 * DAY
        result = reading(name, limits)
        result["codex"]["systemDefault"]["hasAuth"] = False
        self.assertEqual(self.usage_share(result, later), 0.38)

    def test_weekly_usage_uses_exact_seven_day_cutoff_and_prunes_after_eight(self):
        name = "fixture-a-full-id"
        reset = NOW + 6 * DAY
        self.observe(0, 20, week_reset=reset)
        self.observe(0, 50, week_reset=reset, time=NOW + HOUR)
        self.observe(0, 10, week_reset=reset + 7 * DAY, time=reset + HOUR)
        end = NOW + 7 * DAY + 2 * HOUR
        self.observe(0, 25, week_reset=reset + 7 * DAY, time=end)
        limits = account(name, 40, 4, 100)["rateLimits"]
        limits["updatedAt"] = end
        limits["weekly"]["resetsAt"] = reset + 7 * DAY
        result = reading(name, limits)
        result["codex"]["systemDefault"]["hasAuth"] = False
        self.assertEqual(self.usage_share(result, end), 0.25)
        self.quota.observe({}, NOW + 8 * DAY + 2 * HOUR)
        days = json.loads(self.state.read_text())["weekly_usage"]["codex"]["fixture-"]["days"]
        self.assertEqual(sum(points for entries in days.values() for _, points in entries), 25)

    def test_weekly_usage_falls_back_to_current_mean_and_distinguishes_missing(self):
        name = "fixture-a-full-id"
        self.observe(5, 75)
        self.observe(10, 80, time=NOW + HOUR)
        self.observe(20, 99, agent="antigravity", time=NOW + HOUR)
        current = account(name, 20, 2, 90)["rateLimits"]
        current["updatedAt"] = NOW + HOUR
        result = reading(name, current, [account("spare", 100, 7, 100)], [{"id": "missing"}])
        result["codex"]["systemDefault"]["hasAuth"] = False
        self.assertEqual(self.usage_share(result, NOW + HOUR), 0.40)
        self.assertIsNone(self.usage_share(reading("unseen"), NOW + HOUR))
        self.assertIsNone(self.usage_share({}, NOW + HOUR, agent="antigravity"))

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


class PickAccount(unittest.TestCase):
    def setUp(self):
        self.project = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.project / ".coordination/config.toml"
        self.config.parent.mkdir()
        self.env = {**os.environ, "COORDINATION_KIT_HOME": str(self.project / "learning"),
                    "ORCA_CLI_COMMAND": str(self.project / "no-real-orca")}

    def run_picker(self, result, *args, now=NOW):
        path = self.project / "input.json"
        path.write_text(json.dumps({"result": result}), encoding="utf-8")
        return subprocess.run([sys.executable, KIT / "scripts/pick_account.py", "--input", str(path),
                               "--now", str(now), *args], cwd=self.project, env=self.env,
                              capture_output=True, text=True)

    def pick(self, accounts, *args, active=None):
        result = reading(active, account("", 90, 1, 100)["rateLimits"], accounts)
        run = self.run_picker(result, *args)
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

    def test_system_is_last_and_restore_uses_the_previous_account(self):
        self.assertEqual(self.pick([account("A", 40, 1, 0)])[1]["account"], "system")
        _, lines = self.pick([account("A", 40, 1, 100)], active="old")
        self.assertTrue(lines["restore"].endswith("--account old"))

    def test_week_only_admission_uses_starting_coefficient(self):
        self.config.write_text("[accounts]\nweekly_per_5h_window = 50\nuse_system_account = 'never'\n")
        passes, fails = account("passes", 7, 1, 0), account("fails", 6, 0.2, 0)
        for entry in (passes, fails):
            del entry["rateLimits"]["session"]
        self.assertEqual(self.pick([passes, fails], "--size", "medium")[1]["account"], "passes")
        self.assertEqual(self.pick([fails], "--size", "medium")[0], 3)

    def test_rounded_zero_task_estimate_does_not_admit_exhausted_windows(self):
        import quota

        with patch.dict(os.environ, self.env):
            for _ in range(10):
                quota.record_task("codex", "unknown", "small", 0, self.project)
        result = reading("empty-week", account("empty-week", 0, 0.1, 100)["rateLimits"],
                         [account("empty-5h", 90, 1, 0), account("usable", 50, 6, 100)])
        run = self.run_picker(result, "--size", "small")
        self.assertEqual(run.stdout.splitlines()[0], "account: usable")

    def test_ignore_5h_checks_weekly_cost_but_ignores_the_5h_balance(self):
        self.config.write_text("[accounts]\nignore_5h = true\nweekly_per_5h_window = 20\n")
        accounts = [account("fits", 8, 0.2, 0), account("below-weekly-cost", 7, 0.1, 100)]
        self.assertEqual(self.pick(accounts)[1]["account"], "fits")

    def test_picker_uses_learned_estimates_for_the_accounts_plan(self):
        import quota

        first = account("fixture-learned", 95, 2, 100)["rateLimits"]
        second = account("fixture-learned", 65, 2, 0)["rateLimits"]
        first["planType"] = second["planType"] = "plus"
        second["updatedAt"] = NOW + 60_000
        with patch.dict(os.environ, self.env):
            quota.observe(reading("fixture-learned", first), NOW)
            quota.observe(reading("fixture-learned", second), NOW + 60_000)
            for _ in range(10):
                quota.record_task("codex", "plus", "small", 30, self.project)
        plus = account("preferred", 8, 0.5, 100)
        plus["rateLimits"]["planType"] = "plus"
        pro = account("fallback", 8, 1, 100)
        pro["rateLimits"]["planType"] = "pro"
        self.assertEqual(self.pick([plus, pro], "--size", "small")[1]["account"], "fallback")

    def test_unused_is_fallback_unless_explicitly_allowed(self):
        accounts = [account("started", 35, 4, 100), account("unused", 100, 7, 100)]
        self.assertEqual(self.pick(accounts)[1]["account"], "started")
        self.assertEqual(self.pick(accounts, "--exclude", "started", "--exclude", "system")[1]["account"], "unused")
        self.assertEqual(self.pick(accounts, "--allow-unused")[1]["account"], "unused")

    def test_unused_managed_account_goes_before_started_system_with_last_policy(self):
        accounts = [account("unused", 100, 7, 100), account("ineligible", 80, 1, 0)]
        self.assertEqual(self.pick(accounts)[1]["account"], "unused")
        self.assertEqual(self.pick(accounts, "--exclude", "unused")[1]["account"], "system")
        self.assertEqual(self.pick(accounts, "--allow-unused")[1]["account"], "unused")
        self.config.write_text("[accounts]\nuse_system_account = 'any'\n", encoding="utf-8")
        self.assertEqual(self.pick(accounts)[1]["account"], "system")

    def test_close_accounts_sort_by_weekly_reset_then_id_for_all_sizes(self):
        accounts = [account("Z", 80, 4, 100), account("B", 38, 2, 95), account("A", 38, 2, 80)]
        for size in ("small", "medium", "large"):
            self.assertEqual(self.pick(accounts, "--size", size)[1]["account"], "A")
        self.assertEqual(self.pick(accounts, "--current", "Z")[1]["account"], "Z")

    def test_switch_margin_includes_accounts_twenty_percent_below_the_best(self):
        accounts = [account("best", 70, 4, 100), account("within-margin", 28, 2, 100)]
        self.assertEqual(self.pick(accounts)[1]["account"], "within-margin")

    def test_reset_credit_priority_and_both_reminder_thresholds(self):
        other = account("other", 80, 1, 100)
        low_week = account("lowweek", 10, 6, 100)
        low_week["rateLimits"]["rateLimitResetCredits"] = {"availableCount": 1, "nextExpiresAt": NOW + DAY}
        run = self.run_picker(reading("other", other["rateLimits"], [low_week]))
        self.assertTrue(run.stdout.startswith("account: lowweek\n"))
        self.assertIn("90% of weekly quota used", run.stdout)
        self.assertNotIn("expires within 24h", run.stdout)
        low_week["rateLimits"]["weekly"]["usedPercent"] = 89
        low_week["rateLimits"]["rateLimitResetCredits"]["nextExpiresAt"] = NOW + DAY - 1
        run = self.run_picker(reading("other", other["rateLimits"], [low_week]))
        self.assertIn("expires within 24h", run.stdout)
        self.assertNotIn("90% of weekly quota used", run.stdout)
        low_week["rateLimits"]["weekly"]["usedPercent"] = 99
        self.assertEqual(self.run_picker(reading("other", other["rateLimits"], [low_week])).stdout
                         .splitlines()[0], "account: other")

    def test_synthetic_system_id_respects_policy_and_selects_the_orca_alias(self):
        system = account("codex-system-fixture", 99, 0.5, 100)
        system["rateLimits"]["rateLimitResetCredits"] = {"availableCount": 1}
        ordinary = account("managed", 80, 3, 100)
        result = reading("managed", ordinary["rateLimits"], [system])
        run = self.run_picker(result)
        self.assertTrue(run.stdout.startswith("account: managed\n"))
        run = self.run_picker(result, "--exclude", "managed")
        self.assertEqual(run.stdout.splitlines()[:3], ["account: codex-system-fixture",
                         "select:  orca account select --agent codex --account system",
                         "restore: orca account select --agent codex --account managed"])
        self.config.write_text("[accounts]\nuse_system_account = 'never'\n")
        self.assertEqual(self.run_picker(result, "--exclude", "managed").returncode, 3)
        self.config.write_text("[accounts]\nuse_system_account = 'any'\n")
        self.assertTrue(self.run_picker(result).stdout.startswith("account: codex-system-fixture\n"))
        self.assertEqual(self.run_picker(result, "--exclude", "system").stdout.splitlines()[0], "account: managed")

    def test_missing_quota_is_shown_in_list_and_selection(self):
        active = account("active", 90, 1, 75)
        result = reading("active", active["rateLimits"], roster=[{"id": "missing-account"}])
        for args in ((), ("--list",)):
            run = self.run_picker(result, *args)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("missing-    no quota data", run.stdout)

    def test_stale_reads_are_retried_once_and_the_best_available_read_is_used(self):
        import pick_account

        stale = account("active", 90, 1, 75)["rateLimits"]
        stale["updatedAt"] = NOW - 30 * 60_000 - 1
        fresh = account("active", 80, 1, 70)["rateLimits"]
        original = reading("active", stale)
        for retry, remains_stale in ((reading("active", fresh), False), (original, True),
                                     (reading("active"), True), (ValueError("offline"), True)):
            output = io.StringIO()
            with (patch.dict(os.environ, self.env), patch.object(sys, "argv", ["picker", "--now", str(NOW)]),
                  patch("quota.load_settings", return_value={"language": "en", "use_system_account": "last"}),
                  patch("quota.load_result", side_effect=[original, retry]) as load,
                  redirect_stdout(output)):
                pick_account.main()
            self.assertEqual(load.call_count, 2)
            self.assertEqual("stale" in output.getvalue(), remains_stale)
            self.assertTrue(output.getvalue().startswith("account: active\n"))

    def test_live_picker_learns_reads_created_during_the_orca_call(self):
        import pick_account

        clock = NOW
        limits = account("active", 80, 1, 75)["rateLimits"]

        def orca_result(_):
            nonlocal clock
            clock += 60_000
            limits["updatedAt"] = clock
            return reading("active", limits)

        with (patch.dict(os.environ, self.env), patch.object(sys, "argv", ["picker"]),
              patch("pick_account.time.time", side_effect=lambda: clock / 1000),
              patch("quota.load_result", side_effect=orca_result), redirect_stdout(io.StringIO())):
            pick_account.main()
        state = json.loads((self.project / "learning/quota.json").read_text())
        self.assertEqual(state["readings"]["codex/unknown"]["active"][0][0], clock)

    def test_list_and_pick_warn_when_the_whole_pool_is_projected_to_run_out(self):
        start_a, start_b = account("A", 50, 3, 100), account("B", 55, 3, 100)
        start_b["rateLimits"]["session"] = None
        first = reading("A", start_a["rateLimits"], [start_b])
        first["codex"]["systemDefault"]["hasAuth"] = False
        self.assertNotIn("projected to run out", self.run_picker(first, "--list").stdout)
        end_a, end_b = account("A", 25, 3, 100), account("B", 20, 3, 100)
        end_b["rateLimits"]["session"] = None
        later = NOW + HOUR
        for entry in (end_a, end_b):
            entry["rateLimits"]["updatedAt"] = later
        second = reading("A", end_a["rateLimits"], [end_b])
        second["codex"]["systemDefault"]["hasAuth"] = False
        for args in ((), ("--list",)):
            run = self.run_picker(second, *args, now=later)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertIn("projected to run out in 1.0h", run.stdout)
        unknown = reading("A", end_a["rateLimits"], [end_b])
        self.assertNotIn("projected to run out", self.run_picker(unknown, now=later).stdout)
        self.assertIn("system      no quota data", self.run_picker(unknown, "--list", now=later).stdout)
        unknown["codex"]["systemDefault"]["hasAuth"] = False
        unknown["codex"]["accounts"] = [{"id": "missing"}]
        self.assertNotIn("projected to run out", self.run_picker(unknown, now=later).stdout)

    def test_configured_language_localizes_status_and_bad_config_exits_two(self):
        self.config.write_text('language = "zh"\n', encoding="utf-8")
        result = reading("old", account("old", 80, 5, 80)["rateLimits"], roster=[{"id": "missing"}])
        self.assertIn("缺少额度读数", self.run_picker(result, "--list").stdout)
        self.config.write_text('language = "zh"\n[accounts]\nignore_5h = 5\n', encoding="utf-8")
        run = self.run_picker(result)
        self.assertEqual(run.returncode, 2)
        self.assertIn("ignore_5h 必须是 true 或 false", run.stderr)

    def test_5h_reset_suggestion_is_preserved_when_no_account_fits(self):
        low = account("low", 50, 6, 20)
        run = self.run_picker(reading("low", low["rateLimits"]))
        self.assertEqual(run.returncode, 3)
        self.assertIn("next 5h reset in 3.0h", run.stdout)

    def test_localized_quota_read_error_exits_two(self):
        import pick_account

        with (patch.object(sys, "argv", ["picker", "--now", str(NOW)]),
              patch("quota.load_settings", return_value={"language": "zh"}),
              patch("quota.load_result", side_effect=ValueError("fixture error")),
              redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as raised):
            pick_account.main()
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("无法读取额度", error.getvalue())
