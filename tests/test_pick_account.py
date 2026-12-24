"""Synthetic Orca quota fixtures. Run with: python3 -m unittest discover tests."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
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
