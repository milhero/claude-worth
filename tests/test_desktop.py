"""live.json, the words for the desktop app, and going on after a limit."""

import json
import os
import time
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

from ccsl import (account, awake, cache, config, desktop, live, paths, processes, project_costs,
                  report_cli, session_project)
from tests.helpers import Sandbox, answer, cost

SOON = (datetime.now(timezone.utc) + timedelta(hours=9)).replace(microsecond=0)
RESET = SOON.strftime("%Y-%m-%dT%H:%M:%SZ")
CARD = {"plan": {"status": "ok", "plan": "Ultra", "windows": [
    {"label": "Weekly · all models", "percentUsed": 8, "resetsAt": RESET},
    {"label": "Weekly · Fable", "percentUsed": 6, "resetsAt": RESET},
    {"label": "5-hour limit", "percentUsed": 41.25, "resetsAt": RESET}]},
    "context": {"tokensUsed": 5}}
APP = {"CLAUDE_CODE_ACCOUNT_UUID": "acc-ada", "CLAUDE_CODE_ORGANIZATION_UUID": "org-ada"}


class Desk(Sandbox):
    def setUp(self):
        super().setUp()
        self.data.mkdir(parents=True)
        app = mock.patch.dict(os.environ, APP)
        app.start()
        self.addCleanup(app.stop)
        # Linux has no way to be held awake; the rules are the same everywhere.
        held = mock.patch.object(awake, "is_held", return_value=True)
        self.is_held = held.start()
        self.addCleanup(held.stop)

    def terminal_login(self, who="bob"):
        paths.credentials_file().write_text(json.dumps({"claudeAiOauth": {
            "accessToken": "t", "subscriptionType": "pro", "rateLimitTier": "default_claude_ai",
            "accountUuid": "acc-" + who, "organizationUuid": "org-" + who}}), encoding="utf-8")

    def summary(self, **more):
        content = dict({"generated": "g1", "projects": [], "sessions": {}, "families": {},
                        "today": {"day": date.today().isoformat(),
                                  "projects": {"aurora": 10.0, "part": 2.0}}}, **more)
        project_costs.summary_path().write_text(json.dumps(content), encoding="utf-8")

    def process(self, session, status="busy", pid=None):
        folder = self.claude / "sessions"
        folder.mkdir(exist_ok=True)
        pid = pid or os.getpid()
        (folder / (session + ".json")).write_text(json.dumps(
            {"pid": pid, "sessionId": session, "status": status}), encoding="utf-8")

    def ask(self, **data):
        cfg = dict(config.load(), _lang="en")
        self.awake, self.refresh = mock.Mock(), mock.Mock()
        return desktop.answer(dict({"session": "s"}, **data), cfg,
                              spawn_awake=self.awake, spawn_refresh=self.refresh)


class TestLogins(Desk):
    def test_the_app_names_its_own_login(self):
        self.terminal_login("bob")
        self.assertFalse(account.token_fits())
        app = account.identity()
        with mock.patch.dict(os.environ, {k: "" for k in APP}):
            self.assertNotEqual(account.identity(), app)
            self.assertTrue(account.token_fits())
        self.terminal_login("ada")
        self.assertTrue(account.token_fits())
        self.assertEqual(account.identity(), app)

    def test_plan_and_limits_are_those_of_the_app(self):
        self.terminal_login("bob")
        cache.write(cache.default_path(), {"limits": [
            {"kind": "weekly_all", "percent": 54, "resets_at": RESET}]})
        live.remember(CARD)
        known = live.snapshot()
        self.assertEqual(known["plan"], "Ultra")
        self.assertEqual(known["windows"][0]["used_percent"], 8)

    def test_the_other_logins_plan_is_never_shown_in_the_app(self):
        self.terminal_login("bob")
        known = live.snapshot()
        self.assertNotIn("plan", known)
        self.assertNotIn("windows", known)

    def test_an_unreadable_card_keeps_the_last_reading(self):
        live.remember(CARD)
        self.assertFalse(live.remember({"plan": {"status": "unavailable"}}))
        self.assertFalse(live.remember(None))
        self.assertEqual(live.snapshot()["plan"], "Ultra")

    def test_nothing_personal_is_stored(self):
        live.remember(CARD)
        held = live.reading_path().read_text(encoding="utf-8")
        for word in ("ada", "context", "tokens"):
            self.assertNotIn(word, held)


class TestContract(Desk):
    def test_shape_of_the_file(self):
        self.summary(families={"part": {"parent": "aurora"}})
        self.process("s")
        self.ask(usage=CARD, agents=2)
        held = json.loads(live.live_path().read_text(encoding="utf-8"))
        self.assertEqual(set(held), {"updated_at", "plan", "windows", "today", "agents_running"})
        self.assertRegex(held["updated_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(held["windows"], [
            {"id": "week_all", "label": "Week", "used_percent": 8, "resets_at": RESET},
            {"id": "week_fable", "label": "Week Fable", "used_percent": 6, "resets_at": RESET},
            {"id": "five_hour", "label": "5 hours", "used_percent": 41.2, "resets_at": RESET}])
        self.assertEqual(held["today"], {
            "api_usd": 12.0, "projects": [{"name": "aurora", "api_usd": 12.0}]})
        self.assertEqual(held["agents_running"], 3)
        self.assertEqual([p.name for p in self.data.glob("live.json.tmp*")], [])

    def test_what_is_unknown_is_left_out(self):
        self.assertEqual(set(live.write()), {"updated_at", "agents_running"})

    def test_a_window_that_has_reset_says_nothing(self):
        live.remember({"plan": {"status": "ok", "plan": "Ultra", "windows": [
            {"label": "Weekly · all models", "percentUsed": 99,
             "resetsAt": "2026-01-01T00:00:00Z"}]}})
        self.assertNotIn("windows", live.snapshot())

    def test_another_models_week_is_drawn_but_has_no_id_in_the_file(self):
        drawn = self.ask(usage={"plan": {"status": "ok", "plan": "Ultra", "windows": [
            {"label": "Weekly · Opus", "percentUsed": 81, "resetsAt": RESET}]}})
        self.assertEqual([(g["label"], g["level"]) for g in drawn["gauges"]], [("Opus", "crit")])
        self.assertNotIn("windows", live.snapshot())


class TestToday(Desk):
    def usd(self):
        return live.today()["api_usd"]

    def test_the_summary_adds_up_the_day(self):
        repo = self.repo("code", "aurora")
        now = datetime.now(timezone.utc)
        old = (now - timedelta(days=3)).isoformat().replace("+00:00", "Z")
        new = now.isoformat().replace("+00:00", "Z")
        for name, when in (("a", old), ("b", new)):
            stamp = datetime.fromisoformat(when.replace("Z", "+00:00")).timestamp() * 1000
            self.log("p", name, [answer(cwd=repo, when=when, request=name),
                                 cost(4.0, int(stamp), session=name)])
        report_cli.collect_and_summarize()
        self.assertEqual(live.today()["projects"], [{"name": "aurora", "api_usd": 4.0}])

    def test_running_sessions_add_what_is_new(self):
        self.summary()
        live.count("new", "aurora", 1.5)
        live.count("new", "aurora", 2.0)
        self.assertAlmostEqual(self.usd(), 14.0)

    def test_a_session_the_summary_holds_counts_only_from_now_on(self):
        self.summary(sessions={"s": {"aurora": 90.0}})
        live.count("s", "aurora", 95.0)
        self.assertAlmostEqual(self.usd(), 12.0)
        live.count("s", "aurora", 96.0)
        self.assertAlmostEqual(self.usd(), 13.0)
        # A resumed session counts from zero again.
        live.count("s", "aurora", 0.5)
        self.assertAlmostEqual(self.usd(), 13.5)

    def test_a_new_summary_holds_what_was_added_before(self):
        self.summary()
        live.count("s", "aurora", 3.0)
        self.summary(generated="g2", sessions={"s": {"aurora": 3.0}})
        self.assertAlmostEqual(self.usd(), 12.0)
        live.count("s", "aurora", 3.25)
        self.assertAlmostEqual(self.usd(), 12.25)

    def test_yesterdays_sum_is_not_todays(self):
        self.summary(today={"day": "2026-01-01", "projects": {"aurora": 5.0}})
        self.assertIsNone(live.today())
        self.ask()
        self.refresh.assert_not_called()  # cost tracking is off
        config.default_path().write_text('{"cost_tracking": true}', encoding="utf-8")
        self.ask()
        self.refresh.assert_called_once_with(soon=True)


class TestAtWork(Desk):
    def test_only_living_busy_sessions_count(self):
        self.process("a")
        self.process("b", status="idle")
        self.process("c", pid=2 ** 22 + 12345)
        self.assertEqual([s["sessionId"] for s in processes.busy_sessions()], ["a"])

    def test_subagents_are_told_by_the_session_or_seen_in_their_logs(self):
        self.process("a")
        log = self.log("p/a/subagents", "agent-1", [{}])
        self.assertEqual(live.agents_running(), 2)
        old = time.time() - live.SILENT - 5
        os.utime(log, (old, old))
        self.assertEqual(live.agents_running(), 1)
        live.report_agents("a", 4)
        self.assertEqual(live.agents_running(), 5)

    def test_alive(self):
        self.assertTrue(processes.alive(os.getpid()))
        for nobody in (0, -1, None, True, "1"):
            self.assertFalse(processes.alive(nobody))


class TestTimes(unittest.TestCase):
    NOW = datetime(2026, 12, 29, 17, 30).astimezone().timestamp()

    def test_spans_and_clock_times(self):
        for text, minutes in (("3 min", 3), ("3m", 3), ("in 2 Stunden", 120), ("2h", 120),
                              ("17:45", 15), ("um 18.30 Uhr", 60), ("07:05", 13 * 60 + 35)):
            self.assertEqual(awake.parse_time(text, self.NOW), self.NOW + minutes * 60, text)
        for text in ("", "soon", "25:00", "7", None, "3 bananas", "30 sec", "3 months"):
            self.assertIsNone(awake.parse_time(text, self.NOW), text)

    def test_a_clock_time_stays_so_when_the_clocks_change(self):
        for evening in (datetime(2027, 3, 27, 22, 0), datetime(2026, 10, 24, 22, 0)):
            at = datetime.fromtimestamp(awake.parse_time("07:05", evening.timestamp()))
            self.assertEqual((at.day, at.hour, at.minute), (evening.day + 1, 7, 5))

    def test_only_a_full_window_is_waited_for(self):
        at = datetime.fromtimestamp(self.NOW, timezone.utc)
        early, late = ((at + timedelta(hours=h)).isoformat() for h in (2, 30))
        full = [{"percent": 100, "resets_at": early}, {"percent": 60, "resets_at": late}]
        self.assertEqual(awake.after_reset(full, self.NOW), self.NOW + 7200 + awake.AFTER_RESET)
        full[1]["percent"] = 100
        self.assertEqual(awake.after_reset(full, self.NOW),
                         self.NOW + 30 * 3600 + awake.AFTER_RESET)
        self.assertIsNone(awake.after_reset([{"percent": 97, "resets_at": early}], self.NOW))
        # At 99 a window is as good as full, but not beside one that is.
        full[1]["percent"] = 99
        self.assertEqual(awake.after_reset(full, self.NOW), self.NOW + 7200 + awake.AFTER_RESET)
        self.assertEqual(awake.after_reset(full[1:], self.NOW),
                         self.NOW + 30 * 3600 + awake.AFTER_RESET)
        self.assertIsNone(awake.after_reset([{"percent": 100, "resets_at": None}], self.NOW))


class TestGoingOn(Desk):
    FULL = {"plan": {"status": "ok", "plan": "Ultra", "windows": [
        {"label": "Weekly · all models", "percentUsed": 100, "resetsAt": RESET}]}}

    def setUp(self):
        super().setUp()
        self.process("s", status="idle")

    def test_a_booked_time_is_handed_out_once(self):
        said = self.ask(ask="wake", args="3 min")
        self.assertIn("continues", said["say"])
        self.assertAlmostEqual(said["wake"]["at"] / 1000, time.time() + 180, delta=5)
        self.awake.assert_called_once_with()
        self.assertNotIn("go_on", self.ask(ask="take"))
        awake.book("s", time.time() - 1, "go")
        self.assertEqual(self.ask(ask="take")["go_on"], "go")
        self.assertNotIn("go_on", self.ask(ask="take"))

    def test_cancel_and_nonsense(self):
        self.ask(ask="wake", args="2h")
        self.assertIsNone(self.ask(ask="wake", args="off")["wake"])
        self.assertIn("/worth wake", self.ask(ask="wake", args="whenever")["say"])
        self.awake.assert_not_called()

    def test_wake_at_the_reset_of_the_fullest_window(self):
        self.assertIn("No reset", self.ask(ask="wake", args="reset")["say"])
        said = self.ask(usage=CARD, ask="wake", args="reset")
        wait = said["wake"]["at"] / 1000 - SOON.timestamp()
        self.assertTrue(awake.AFTER_RESET <= wait < awake.AFTER_RESET + awake.SPREAD)

    def test_all_full_windows_have_to_reset(self):
        late = SOON + timedelta(days=2)
        said = self.ask(ask="wake", args="reset", usage={"plan": {
            "status": "ok", "plan": "Ultra", "windows": [
                {"label": "5-hour limit", "percentUsed": 100, "resetsAt": RESET},
                {"label": "Weekly · all models", "percentUsed": 100,
                 "resetsAt": late.strftime("%Y-%m-%dT%H:%M:%SZ")}]}})
        self.assertGreater(said["wake"]["at"] / 1000, late.timestamp())

    def stopped(self):
        return self.ask(usage=self.FULL, ask="limit")

    def test_a_stopped_session_is_offered_to_go_on(self):
        drawn = self.stopped()
        self.assertRegex(drawn["offer"]["button"], r"^Auto-continue (today|tomorrow) \d\d:\d\d$")
        self.assertIsNone(drawn["wake"])
        # Nobody has said yes yet: nothing is held awake, nothing begins.
        self.awake.assert_not_called()
        self.assertEqual(awake.all_booked(going=False), [])
        drawn = self.ask(ask="wake", args="reset")
        self.assertIsNone(drawn["offer"])
        self.assertTrue(drawn["wake"]["isLimit"])
        self.awake.assert_called_once_with()
        # Taken back, it is an offer again, not lost.
        drawn = self.ask(ask="wake", args="off")
        self.assertEqual((bool(drawn["offer"]), drawn["wake"]), (True, None))
        self.assertEqual(awake.all_booked(going=False), [])

    def pass_the_reset(self):
        path = awake._booking("s")
        path.write_text(json.dumps(dict(json.loads(path.read_text(encoding="utf-8")),
                                        at=time.time() - 1)), encoding="utf-8")

    def is_woken(self):
        self.pass_the_reset()
        return "go_on" in self.ask(ask="take")

    def test_after_the_reset_the_person_can_go_on_at_once(self):
        self.stopped()
        self.pass_the_reset()
        self.assertTrue(self.ask()["offer"]["isFree"])
        said = self.ask(ask="wake", args="now")
        self.assertIn("reset", said["go_on"])
        self.assertIsNone(said["offer"])
        self.assertNotIn("go_on", self.ask(ask="wake", args="now"))

    def test_claude_code_in_a_terminal_waits_by_itself_unless_told_not_to(self):
        self.assertTrue(self.stopped()["offer"]["isWaiting"])
        settings = paths.settings_file()
        settings.write_text('{"autoContinueAtUsageLimit": false}', encoding="utf-8")
        self.assertFalse(self.ask()["offer"]["isWaiting"])
        settings.unlink()
        awake.book("s", time.time() + 90000, "go", limit=True, by=None, stopped=True)
        self.assertFalse(self.ask()["offer"]["isWaiting"])

    def test_an_offer_nobody_took_starts_nothing(self):
        self.stopped()
        self.assertFalse(self.is_woken())
        # Switched on after the reset, old stops stay what they are.
        self.stopped()
        self.pass_the_reset()
        self.assertIsNone(self.ask(ask="keep_going", args="on")["wake"])
        self.assertNotIn("go_on", self.ask(ask="take"))

    def test_the_switch_reaches_sessions_that_wait_already(self):
        self.stopped()
        drawn = self.ask(ask="keep_going", args="on")
        self.assertTrue(drawn["wake"] and not drawn["offer"])
        drawn = self.ask(ask="keep_going", args="off")
        self.assertTrue(drawn["offer"] and not drawn["wake"])
        self.assertFalse(self.is_woken())
        # What the person asked for does not hang on the switch.
        self.stopped()
        self.ask(ask="wake", args="reset")
        self.ask(ask="keep_going", args="on")
        self.assertIsNotNone(self.ask(ask="keep_going", args="off")["wake"])
        self.assertTrue(self.is_woken())

    def test_a_finished_session_is_left_alone(self):
        for going, by_hand in ((True, False), (False, True), (False, False)):
            self.ask(ask="keep_going", args="on" if going else "off")
            self.stopped()
            if by_hand:
                self.ask(ask="wake", args="reset")
            drawn = self.ask(ask="settle")
            self.assertEqual((drawn["offer"], drawn["wake"]), (None, None), (going, by_hand))
            self.assertEqual(awake.all_booked(going=going), [])
            if awake.booked("s"):
                self.assertFalse(self.is_woken())

    def test_what_was_asked_for_holds_when_the_limit_stops_it_again(self):
        self.ask(usage=CARD, ask="wake", args="reset")
        self.assertIsNone(self.ask(ask="settle")["wake"])
        self.assertIsNotNone(self.stopped()["wake"])

    def test_a_time_of_the_person_holds_also_for_a_finished_session(self):
        self.ask(ask="wake", args="3 min")
        self.assertIsNotNone(self.ask(ask="settle")["wake"])
        # Before the reset it would only meet the limit again, so it moves.
        self.assertGreater(self.stopped()["wake"]["at"] / 1000, SOON.timestamp())
        late = SOON.timestamp() + 7200
        awake.book("s", late, "go")
        self.assertAlmostEqual(self.stopped()["wake"]["at"] / 1000, late, delta=1)

    def test_the_button_keeps_the_time_of_the_stop(self):
        """Pressed between reset and start, another window is the fullest one."""
        at = awake.after_reset(live.reduce_reading(self.FULL)["windows"])
        self.stopped()
        live.remember(CARD)
        said = self.ask(ask="wake", args="reset")
        self.assertAlmostEqual(said["wake"]["at"] / 1000, at, delta=awake.SPREAD)
        # And with an old button after that time it goes on at once.
        self.ask(ask="wake", args="off")
        self.pass_the_reset()
        self.assertIn("go_on", self.ask(ask="wake", args="reset"))

    def test_only_what_limits_its_model_stops_a_session(self):
        late = (SOON + timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
        both = {"plan": {"status": "ok", "plan": "Ultra", "windows": [
            {"label": "5-hour limit", "percentUsed": 100, "resetsAt": RESET},
            {"label": "Weekly · Fable", "percentUsed": 100, "resetsAt": late}]}}
        self.ask(ask="limit", usage=both, model="claude-sonnet-5-6")
        self.assertLess(awake.booked("s")["at"], SOON.timestamp() + 200)
        drawn = self.ask(ask="limit", usage=both, model="claude-fable-5-2")
        self.assertGreater(awake.booked("s")["at"], SOON.timestamp() + 86400)
        self.assertEqual([g["applies"] for g in drawn["gauges"]], [True, True])
        self.assertEqual([g["applies"] for g in self.ask(model="opus")["gauges"]], [True, False])

    def test_at_a_stop_the_numbers_of_the_session_win(self):
        live.remember(CARD)
        own = [{"kind": "five_hour", "percentUsed": 100, "resetsAt": RESET}]
        self.assertIsNone(self.ask(rate_limits=own)["offer"])
        self.assertIsNotNone(self.ask(ask="limit", rate_limits=own)["offer"])

    def test_of_two_numbers_for_one_window_the_higher_counts(self):
        older = [{"kind": "seven_day", "percentUsed": 97, "resetsAt": RESET}]
        self.assertIsNotNone(self.ask(usage=self.FULL, ask="limit", rate_limits=older)["offer"])
        awake.cancel("s")
        self.assertIsNotNone(self.ask(ask="limit", rate_limits=older)["offer"])

    def test_the_week_of_another_login_delays_nothing(self):
        def iso(when):
            return when.strftime("%Y-%m-%dT%H:%M:%SZ")
        late = iso(SOON + timedelta(days=4))
        live.remember({"plan": {"status": "ok", "plan": "Ultra", "windows": [
            {"label": "Weekly · all models", "percentUsed": 40, "resetsAt": late},
            {"label": "Weekly · Fable", "percentUsed": 100, "resetsAt": late}]}})
        own = [{"kind": "five_hour", "percentUsed": 100, "resetsAt": RESET},
               {"kind": "seven_day", "percentUsed": 60, "resetsAt": iso(SOON + timedelta(days=2))}]
        self.ask(ask="limit", rate_limits=own, model="claude-fable-5-2")
        self.assertLess(awake.booked("s")["at"], SOON.timestamp() + 200)

    def test_a_window_names_its_model_in_words_for_people(self):
        for label, model, is_own in (
                ("Fable", "claude-fable-5-2", True), ("Fable 5", "claude-fable-5-2", True),
                ("Sonnet only", "claude-sonnet-5-6", True), ("Claude Fable", "claude-opus-5-6", False),
                ("Fable 5", "claude-opus-5-6", False), (None, "claude-opus-5-6", True)):
            self.assertEqual(desktop.applies({"model": label}, model), is_own, (label, model))

    def test_opened_long_after_the_reset_it_only_offers(self):
        self.ask(ask="keep_going", args="on")
        self.stopped()
        self.pass_the_reset()
        drawn = self.ask(ask="take", since=time.time())
        self.assertNotIn("go_on", drawn)
        self.assertTrue(drawn["offer"]["isFree"])
        awake.book("s", time.time() - 1, "go")
        self.assertIn("booked time", self.ask(since=time.time())["offer"]["text"])
        # Open all the time, it goes on.
        self.stopped()
        self.pass_the_reset()
        self.assertIn("go_on", self.ask(ask="take", since=time.time() - 3600))

    def test_a_limit_that_still_stands_is_asked_again_a_few_times(self):
        self.stopped()
        self.ask(ask="wake", args="reset")
        for _ in range(awake.RETRIES):
            self.assertTrue(self.is_woken())
            live.remember(CARD)
            again = self.ask(ask="limit")["wake"]["at"] / 1000
            self.assertAlmostEqual(again, time.time() + awake.RETRY_AFTER, delta=5)
        self.assertTrue(self.is_woken())
        # Then it says that it stands still, and can be told to go on once more.
        drawn = self.ask(ask="limit")
        self.assertIsNone(drawn["wake"])
        self.assertIn("interrupted", drawn["offer"]["text"])
        self.assertTrue(drawn["offer"]["isFree"])
        self.assertEqual(awake.all_booked(going=True), [])
        self.assertIn("go_on", self.ask(ask="wake", args="now"))
        self.assertIsNotNone(self.ask(ask="refused")["wake"])

    def test_an_error_right_after_waking_is_not_the_end(self):
        """No network yet after a sleep, for example."""
        self.assertEqual([self.ask(ask="refused")[k] for k in ("offer", "wake")], [None, None])
        self.stopped()
        self.ask(ask="wake", args="reset")
        self.assertTrue(self.is_woken())
        self.assertIsNotNone(self.ask(ask="refused", working=True)["wake"])
        # Much later it is work that broke off: nothing begins again by itself.
        awake.book("s", time.time() - 1, "go", limit=True, taken=time.time() - 3600)
        drawn = self.ask(ask="refused", working=True)
        self.assertEqual((drawn["wake"], bool(drawn["offer"])), (None, True))

    def test_stopped_again_right_after_waking_it_waits_on(self):
        self.stopped()
        self.ask(ask="wake", args="reset")
        self.assertTrue(self.is_woken())
        self.assertIsNotNone(self.stopped()["wake"])
        # The work of an hour ago is done with; this is a stop of its own.
        awake.book("s", time.time() - 3600, "go", limit=True, taken=time.time() - 3600)
        drawn = self.stopped()
        self.assertEqual((drawn["wake"], bool(drawn["offer"])), (None, True))

    def test_nothing_is_offered_to_a_session_at_work(self):
        self.stopped()
        self.assertIsNone(self.ask(working=True)["offer"])
        self.ask(ask="wake", args="reset")
        self.assertIsNotNone(self.ask(working=True)["wake"])
        self.pass_the_reset()
        self.assertIsNone(self.ask(working=True)["wake"])
        self.assertIsNotNone(self.ask()["wake"])

    def test_the_button_does_not_wait_for_helpers(self):
        self.stopped()
        self.pass_the_reset()
        self.process("s")       # busy with them, while the session itself stands still
        self.assertIn("go_on", self.ask(ask="wake", args="now"))

    def test_a_named_time_taken_back_leaves_the_reset(self):
        for start in ("off", "reset"):
            self.stopped()
            self.ask(ask="wake", args=start)
            at = awake.booked("s")["at"]
            self.ask(ask="wake", args="3 min")
            self.ask(ask="wake", args="5 min")
            self.assertLess(awake.booked("s")["at"], time.time() + 400)
            drawn = self.ask(ask="wake", args="off")
            self.assertFalse(drawn["offer"]["isFree"])
            self.assertEqual(awake.booked("s")["at"], at)
            self.assertIn("limit has reset", awake.booked("s")["text"])

    def test_what_was_declined_stays_so_until_the_reset(self):
        self.ask(ask="keep_going", args="on")
        self.stopped()
        self.assertIsNone(self.ask(ask="wake", args="off")["wake"])
        self.assertIsNone(self.stopped()["wake"])
        self.assertIsNotNone(self.ask(ask="wake", args="reset")["wake"])

    def test_a_session_at_work_is_not_disturbed(self):
        for limit in (False, True):
            for signs in ({"working": True}, {}):
                self.process("s", status="idle" if signs else "busy")
                awake.book("s", time.time() - 1, "go", limit=limit)
                self.assertNotIn("go_on", self.ask(ask="take", **signs))
                # What waits for a reset stays until the work is done.
                self.assertEqual(awake.booked("s") is not None, limit)
        self.assertIsNone(self.ask(ask="settle")["wake"])
        self.process("s", status="idle")
        self.assertNotIn("go_on", self.ask(ask="take"))

    def test_a_word_is_needed_to_turn_a_switch(self):
        self.assertIn("Off:", self.ask(ask="keep_going")["say"])
        self.assertFalse(self.ask()["keep_going"])

    def test_a_broken_settings_file_is_named_and_left_alone(self):
        config.default_path().write_text('{"theme": ', encoding="utf-8")
        said = self.ask(ask="keep_going", args="on")
        self.assertIn("config.json", said["say"])
        self.assertEqual(config.default_path().read_text(encoding="utf-8"), '{"theme": ')

    def test_where_nothing_is_held_awake_nothing_says_so(self):
        self.is_held.return_value = False
        said = self.ask(ask="keep_going", args="on")
        self.assertNotIn("awake", said["say"] + said["words"]["going_on"])
        self.assertNotIn("awake", self.ask(ask="wake", args="2h")["say"])
        self.awake.assert_not_called()

    def test_a_limit_books_only_when_wanted_and_only_when_full(self):
        self.assertIsNone(self.stopped()["wake"])
        awake.cancel("s")
        self.assertTrue(self.ask(ask="keep_going", args="on")["keep_going"])
        self.assertIsNone(self.ask(usage=CARD, ask="limit")["wake"])
        self.assertIsNotNone(self.ask(usage=self.FULL, ask="limit")["wake"])

    def test_the_switch_keeps_the_other_settings(self):
        config.default_path().write_text('{"theme": "traffic", "own": 1}', encoding="utf-8")
        self.assertTrue(self.ask(ask="keep_going", args="on")["keep_going"])
        self.assertEqual(json.loads(config.default_path().read_text(encoding="utf-8")),
                         {"theme": "traffic", "own": 1, "keep_going": True})
        self.assertFalse(self.ask(ask="keep_going", args="off")["keep_going"])

    def test_keeping_the_cache_warm_is_a_switch_with_hours(self):
        self.assertEqual(self.ask()["keep_warm"], 0)
        said = self.ask(ask="keep_warm", args="on")
        self.assertEqual(said["keep_warm"], 4)
        self.assertIn("4 hours", said["say"])
        self.assertEqual(said["words"]["warm_on"], said["say"])
        self.assertFalse(said["keep_going"])
        self.assertEqual(self.ask(ask="keep_warm", args="aus")["keep_warm"], 0)

    def test_pace_is_the_share_of_the_window_that_has_passed(self):
        now = datetime(2026, 12, 29, 16, 0, tzinfo=timezone.utc)
        for kind, ahead, even in (("weekly_all", timedelta(hours=14), 92),
                                  ("weekly_scoped", timedelta(days=3, hours=12), 50),
                                  ("session", timedelta(hours=1), 80),
                                  ("session", timedelta(hours=5), 0),
                                  ("session", timedelta(0), 100),
                                  # An end that does not fit the length says nothing.
                                  ("session", timedelta(hours=6), None),
                                  ("weekly_all", timedelta(minutes=-1), None),
                                  ("unknown", timedelta(hours=1), None)):
            window = {"kind": kind, "resets_at": (now + ahead).isoformat()}
            self.assertEqual(desktop.pace(window, now), even, (kind, ahead))
        self.assertIsNone(desktop.pace({"kind": "session", "resets_at": None}, now))

    def test_a_gauge_says_its_pace_in_words(self):
        gauge = self.ask(usage=CARD)["gauges"][0]
        self.assertEqual(gauge["pace_text"], "{}% of the time gone".format(gauge["pace"]))

    def test_the_line_shows_what_the_settings_say(self):
        self.assertEqual(self.ask()["show"],
                         {"limits": True, "project": True, "today": True, "context": False})
        said = self.ask(ask="show", args="context on")
        self.assertTrue(said["show"]["context"])
        self.assertEqual(said["say"], "Now in the line: Context of this session.")
        said = self.ask(ask="show", args="project off")
        self.assertFalse(said["show"]["project"])
        self.assertIn("No longer", said["say"])
        for args in ("", "everything on", "desktop.today off"):
            said = self.ask(ask="show", args=args)
            self.assertIn("/worth show limits", said["say"], args)
        self.assertEqual(said["show"],
                         {"limits": True, "project": False, "today": True, "context": True})

    def test_a_switch_of_the_line_leaves_the_other_settings_alone(self):
        path = config.default_path()
        held = {"show": {"project": False}, "keep_going": True, "mine": 1,
                "desktop": {"today": False}}
        path.write_text(json.dumps(held), encoding="utf-8")
        self.ask(ask="show", args="limits off")
        held["desktop"]["limits"] = False
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), held)
        # What is no object is replaced instead of stopping the switch.
        path.write_text('{"desktop": 3}', encoding="utf-8")
        self.assertTrue(self.ask(ask="show", args="context on")["show"]["context"])

    def test_the_project_has_the_amount_of_the_status_line(self):
        repo = self.repo("code", "aurora")
        self.summary(projects=[{"name": "aurora", "api_usd": 512.4}], sessions={})
        drawn = self.ask(cwd=str(repo), project_dir=str(repo), cost=2.0)
        self.assertEqual(drawn["project"], {"name": "aurora", "label": "aurora, total so far",
                                            "usd": "$514", "total": "$514.40"})
        self.assertEqual(self.ask(cwd=str(repo), project_dir=str(repo), cost=3.5)
                         ["project"]["total"], "$515.90")
        entry = project_costs.running("aurora", "s", 3.5)
        self.assertAlmostEqual(entry["usd"], 515.9)

    def test_an_unknown_value_is_no_zero(self):
        repo = str(self.repo("code", "aurora"))
        self.assertIsNone(self.ask(cwd=repo, project_dir=repo, cost=2.0)["project"])
        self.summary()
        self.assertIsNone(self.ask(cwd=repo, project_dir=repo, cost=0)["project"])
        # Below ten the cents count.
        self.assertEqual(self.ask(cwd=repo, project_dir=repo, cost=2.0)["project"]["usd"], "$2.00")

    def test_the_context_is_drawn_with_its_level(self):
        self.assertIsNone(self.ask()["context"])
        self.assertEqual(self.ask(context=56)["context"],
                         {"label": "Context", "percent": 56, "level": "warn"})
        self.assertEqual(self.ask(context=104.2)["context"]["percent"], 100)

    def test_hours_that_make_no_sense_do_no_harm(self):
        for held, hours in ((1.5, 1.5), (99, 24), (-1, 0), ("4", 0), (True, 0), (None, 0)):
            self.assertEqual(desktop.warm_hours({"keep_warm": True, "keep_warm_hours": held}), hours)


class Machine:
    def __init__(self, battery=False):
        self.held, self.alarms, self.battery = [], [], battery

    def hold(self, on):
        self.held.append(on)

    def wake_at(self, at):
        self.alarms.append(at)
        return True

    def on_battery(self):
        return self.battery


class TestHolding(Desk):
    def run_until_done(self, machine, keep_going=True, during=None):
        """Runs the background process on a clock of its own."""
        clock = [time.time()]
        start = clock[0]

        def sleep(seconds):
            clock[0] += seconds
            if during:
                during(clock[0] - start)
            self.assertLess(clock[0] - start, 7200)
        awake.run(lambda: keep_going, machine=machine, clock=lambda: clock[0], sleep=sleep)
        return clock[0] - start

    def test_holds_until_the_booked_time_and_then_lets_go(self):
        machine, at = Machine(), time.time() + 180
        self.process("s", status="idle")
        awake.book("s", at, "go")

        def pick_up(passed):
            if passed > 185:
                awake.cancel("s")
        took = self.run_until_done(machine, keep_going=False, during=pick_up)
        self.assertEqual((machine.held[0], machine.held[-1]), (True, False))
        self.assertEqual(machine.alarms[0], at - 30)
        self.assertTrue(180 < took < 400, took)

    def test_holds_until_the_work_it_was_woken_for_is_done(self):
        machine, at = Machine(), time.time() + 180
        self.process("s", status="idle")
        awake.book("s", at, "go", limit=True)
        now = {}

        def work(passed):
            if passed > 185 and not now:
                now["taken"] = awake.take("s", at + 1)
                self.process("s")
            if passed > 2600:
                awake.settle("s")
                self.process("s", status="idle")
        took = self.run_until_done(machine, keep_going=False, during=work)
        self.assertTrue(now["taken"])
        # Told once more when the alarm is over, let go only at the end.
        self.assertEqual(machine.held, [True, True, False, False])
        self.assertTrue(2600 < took < 2800, took)
        # Work it does later is again the person's own.
        self.process("s")
        self.assertEqual(awake.needs(False), (False, []))

    def test_helpers_still_at_work_belong_to_what_it_was_woken_for(self):
        self.process("s", status="idle")
        awake.book("s", time.time() - 1, "go", limit=True)
        self.assertIsNotNone(awake.take("s"))
        self.process("s")       # busy as long as a helper runs
        self.ask(ask="settle", agents=2)
        self.assertEqual(awake.needs(False), (True, []))
        self.awake.assert_called_once_with()
        self.ask(ask="settle", agents=0)
        self.assertEqual(awake.needs(False), (False, []))

    def test_a_closed_session_holds_nothing(self):
        machine = Machine()
        awake.book("closed", time.time() + 3600, "go")
        self.assertLess(self.run_until_done(machine, keep_going=True), 200)
        self.assertNotIn(True, machine.held)
        self.assertIsNotNone(awake.booked("closed"))

    def test_holds_while_a_session_works(self):
        machine = Machine()
        self.process("a")

        def finish(passed):
            if passed > 600:
                self.process("a", status="idle")
        took = self.run_until_done(machine, during=finish)
        self.assertEqual(machine.held, [True, False, False][:len(machine.held)])
        self.assertTrue(600 < took < 800, took)

    def test_work_does_not_hold_when_switched_off(self):
        machine = Machine()
        self.process("a")
        self.run_until_done(machine, keep_going=False)
        self.assertNotIn(True, machine.held)

    def test_waiting_does_not_empty_a_battery(self):
        machine = Machine(battery=True)
        self.process("s", status="idle")
        awake.book("s", time.time() + 300, "go")
        self.run_until_done(machine, keep_going=False,
                            during=lambda t: t > 310 and awake.cancel("s"))
        self.assertNotIn(True, machine.held)
        self.assertIsNotNone(machine.alarms[0])

    def test_one_process_per_computer(self):
        from ccsl import locks
        held = locks.acquire(paths.data_file("awake.lock"))
        self.addCleanup(locks.release, held)
        self.assertTrue(awake.running())
        self.assertEqual(awake.run(lambda: True, machine=None), 0)

    def test_a_booking_nobody_came_for_is_dropped(self):
        awake.book("gone", time.time() - awake.FORGET_AFTER - 5, "go")
        awake.book("late", time.time() - awake.PICK_UP - 5, "go")
        self.assertEqual(awake.all_booked(), [])
        self.assertIsNone(awake.booked("gone"))
        self.assertIsNotNone(awake.take("late"))


if __name__ == "__main__":
    unittest.main()
