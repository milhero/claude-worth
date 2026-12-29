"""Everything looked up belongs to the login it was looked up with."""

import importlib.util
import json
import os
import time
import unittest
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from ccsl import account, cache, invoices as inv, paths, plan_history, refresh, sources
from ccsl.model import Gauge
from tests.helpers import Sandbox

ROOT = Path(__file__).resolve().parent.parent
PRO = {"organization": {"organization_type": "claude_pro", "rate_limit_tier": "default_claude_ai"}}
ULTRA = {"organization": {"plan_display_label": "Ultra plan", "organization_type": "claude_max",
                          "rate_limit_tier": "default_claude_max_20x"}}


def week(percent):
    return lambda token, timeout=10: {"limits": [
        {"kind": "weekly_all", "percent": percent, "resets_at": "2099-01-01T06:00:00+00:00"}]}


def profile(answer):
    return lambda token, timeout=10: answer


class Logins(Sandbox):
    """A sandbox that can log in the way Claude Code writes it down."""

    def login(self, who, kind="max", tier="default_claude_max_20x", name="Ultra", at=None,
              in_credentials=True):
        ids = {"accountUuid": "acc-" + who, "organizationUuid": "org-" + who}
        block = {"accessToken": "sk-" + who, "subscriptionType": kind, "rateLimitTier": tier}
        if in_credentials:
            block.update(ids)
        paths.credentials_file().write_text(json.dumps({"claudeAiOauth": block}),
                                            encoding="utf-8")
        paths.global_config().write_text(json.dumps({"oauthAccount": dict(
            ids, emailAddress=who + "@example.org", planDisplayName=name,
            organizationType="claude_" + kind, organizationRateLimitTier=tier,
            profileFetchedAt=int((time.time() if at is None else at) * 1000))}), encoding="utf-8")


class TestIdentity(Logins):
    def test_two_logins_differ_and_nothing_personal_is_kept(self):
        self.login("ada")
        ada = account.identity()
        self.assertEqual(ada, account.identity())
        self.login("bob")
        self.assertNotEqual(ada, account.identity())
        for text in ("ada", "org", "acc", "@"):
            self.assertNotIn(text, ada)

    def test_older_logins_without_ids_are_known_from_the_global_config(self):
        self.login("ada")
        ada = account.identity()
        self.login("ada", in_credentials=False)
        self.assertEqual(account.identity(), ada)

    def test_no_login_has_no_identity(self):
        self.assertIsNone(account.identity())
        self.assertIsNone(account.profile())

    def test_the_profile_of_another_login_is_not_used(self):
        # Between the two writes of a login the files may disagree.
        self.login("ada")
        credentials = paths.credentials_file().read_text(encoding="utf-8")
        self.login("bob", kind="pro", tier="default_claude_ai", name="Pro")
        paths.credentials_file().write_text(credentials, encoding="utf-8")
        self.assertIsNone(account.profile())


class TestPlanAfterALogin(Logins):
    def plan(self):
        shown = account.current_plan()
        return shown and shown[0]

    def test_a_new_login_shows_its_plan_at_once(self):
        self.login("bob", kind="pro", tier="default_claude_ai", name="Pro")
        refresh.run_once(cache.default_path(), "t", fetch=week(80), fetch_profile=profile(PRO),
                         account=account.identity())
        self.assertEqual(self.plan(), "Pro")
        self.login("ada")
        # No lookup in between: Claude Code wrote the plan down at login.
        self.assertEqual(self.plan(), "Ultra")

    def test_a_plan_change_on_the_same_login_comes_from_the_server(self):
        self.login("ada", tier="default_claude_max_5x", name="Max", at=time.time() - 5000)
        self.assertEqual(self.plan(), "Max")
        refresh.run_once(cache.default_path(), "t", fetch=week(1), fetch_profile=profile(ULTRA),
                         account=account.identity())
        self.assertEqual(self.plan(), "Ultra")

    def test_the_newer_of_two_answers_for_one_login_wins(self):
        self.login("ada")
        refresh.run_once(cache.default_path(), "t", fetch=week(1), fetch_profile=profile(PRO),
                         account=account.identity())
        old = time.time() - 1800
        os.utime(cache.plan_path(), (old, old))
        self.assertEqual(self.plan(), "Ultra")

    def test_without_any_login_file_the_stored_plan_still_counts(self):
        cache.write(cache.plan_path(), {"plan": {"name": "Ultra plan", "tier": None}})
        self.assertEqual(self.plan(), "Ultra")

    def test_a_new_login_is_looked_up_without_waiting_for_the_hour(self):
        self.login("bob", kind="pro", tier="default_claude_ai", name="Pro")
        bob = account.identity()
        refresh.run_once(cache.default_path(), "t", fetch=week(80), fetch_profile=profile(PRO),
                         account=bob, seconds=60)
        self.assertFalse(refresh.due(cache.default_path(), 60, bob))
        self.assertFalse(refresh.plan_due(cache.plan_path(), bob))
        self.login("ada")
        ada = account.identity()
        self.assertTrue(refresh.due(cache.default_path(), 60, ada))
        self.assertTrue(refresh.plan_due(cache.plan_path(), ada))
        refresh.run_once(cache.default_path(), "t", fetch=week(3), fetch_profile=profile(ULTRA),
                         account=ada, seconds=60)
        self.assertFalse(refresh.due(cache.default_path(), 60, ada))
        self.assertFalse(refresh.plan_due(cache.plan_path(), ada))

    def test_a_pause_counts_only_for_the_login_that_was_refused(self):
        def limited(token, timeout=10):
            raise urllib.error.HTTPError(sources.USAGE_URL, 429, "Too Many", {}, None)
        target = cache.default_path()
        refresh.run_once(target, "t", fetch=limited, account="bob", seconds=60)
        self.assertFalse(refresh.due(target, 60, "bob"))
        self.assertTrue(refresh.due(target, 60, "ada"))
        # Refused as well: no new attempt with every redraw.
        refresh.run_once(target, "t", fetch=limited, account="ada", seconds=60)
        self.assertFalse(refresh.due(target, 60, "ada"))


class TestLimitsAfterALogin(Logins):
    def test_limits_of_another_login_are_not_shown(self):
        cache.write(cache.default_path(), {"limits": [], "account": "bob"})
        self.assertIsNone(cache.read(cache.default_path(), 300, account="ada"))
        self.assertIsNotNone(cache.read(cache.default_path(), 300, account="bob"))
        self.assertIsNotNone(cache.read(cache.default_path(), 300))

    def test_of_two_running_windows_the_lookup_of_this_login_wins(self):
        # Claude Code's input still carries the last answer of the old login.
        now = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
        old = Gauge("week", "Week", 88, now + timedelta(days=4))
        new = Gauge("week", "Week", 0, now + timedelta(hours=18))
        self.assertEqual(sources.fresher(old, new, now=now).percent, 0)

    def test_after_a_reset_the_running_window_wins(self):
        now = datetime(2026, 12, 29, 12, tzinfo=timezone.utc)
        ended = Gauge("week", "Week", 88, now - timedelta(minutes=5))
        running = Gauge("week", "Week", 2, now + timedelta(days=7))
        self.assertEqual(sources.fresher(running, ended, now=now).percent, 2)
        self.assertEqual(sources.fresher(ended, running, now=now).percent, 2)

    def test_the_line_shows_plan_and_week_of_the_new_login(self):
        spec = importlib.util.spec_from_file_location("statusline_main", ROOT / "statusline.py")
        main = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(main)
        self.login("bob", kind="pro", tier="default_claude_ai", name="Pro")
        refresh.run_once(cache.default_path(), "t", fetch=week(80), fetch_profile=profile(PRO),
                         account=account.identity())
        self.login("ada")
        with mock.patch.object(refresh, "spawn") as started:
            status = main.build_status({}, main.load_config({"CCSL_COST_TRACKING": "0"}))
        self.assertEqual((status.plan, status.plan_tier), ("Ultra", "ultra"))
        self.assertIsNone(status.week)
        started.assert_called_once()


class TestPlanHistoryPerLogin(Logins):
    ULTRA = {"name": "Ultra plan", "tier": "default_claude_max_20x", "kind": "max"}
    PRO = {"name": "Pro plan", "tier": "default_claude_ai", "kind": "pro"}

    def pricing(self, path):
        return inv.Pricing({"Max 20x": 310, "Pro": 31}, 0, plan_history.load(path),
                           plan_history.load_accounts(path))

    def test_switching_the_login_is_no_plan_change(self):
        path = self.root / "h.json"
        self.assertTrue(plan_history.note(self.ULTRA, date(2026, 12, 1), path=path, account="ada"))
        self.assertTrue(plan_history.note(self.PRO, date(2026, 12, 5), path=path, account="bob"))
        plan_history.note(self.ULTRA, date(2026, 12, 6), path=path, account="ada")
        plan_history.note(self.PRO, date(2026, 12, 7), path=path, account="bob")
        known = plan_history.load_accounts(path)
        self.assertEqual([names for _, names in known["ada"]["changes"]], [("Ultra", "Max 20x")])
        self.assertEqual([names for _, names in known["bob"]["changes"]], [("Pro", None)])

    def test_two_subscriptions_running_side_by_side_both_cost(self):
        path = self.root / "h.json"
        plan_history.note(self.ULTRA, date(2026, 12, 1), path=path, account="ada")
        plan_history.note(self.PRO, date(2026, 12, 5), path=path, account="bob")
        p = self.pricing(path)
        self.assertAlmostEqual(p.fee(date(2026, 12, 3)), 10.0)
        self.assertAlmostEqual(p.fee(date(2026, 12, 6)), 11.0)

    def test_a_login_not_seen_for_a_month_no_longer_costs(self):
        path = self.root / "h.json"
        plan_history.note(self.PRO, date(2026, 10, 1), path=path, account="bob")
        plan_history.note(self.ULTRA, date(2026, 10, 1), path=path, account="ada")
        plan_history.note(self.ULTRA, date(2026, 12, 1), path=path, account="ada")
        self.assertAlmostEqual(self.pricing(path).fee(date(2026, 12, 1)), 10.0)

    def test_changes_noted_without_a_login_stay_valid_for_their_days(self):
        path = self.root / "h.json"
        plan_history.note(self.PRO, date(2026, 11, 1), path=path)
        plan_history.note(self.ULTRA, date(2026, 12, 1), path=path, account="ada")
        p = self.pricing(path)
        self.assertAlmostEqual(p.fee(date(2026, 11, 10)), 31 / 30)
        self.assertAlmostEqual(p.fee(date(2026, 12, 2)), 10.0)


if __name__ == "__main__":
    unittest.main()
