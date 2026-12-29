"""Tokens become money at the published ratios, and every answer counts once."""

import json
import unittest
from datetime import date, datetime

from ccsl import archive, attribution, checks, compare, daily_rates, invoices as inv, live
from ccsl import other_machines, rules, timeline
from tests.helpers import Sandbox, answer, cost
from tests.test_timeline import Work, at

M = 1_000_000


def usage(inp=0, out=0, read=0, hour=0, five=0, speed="standard"):
    return {"input_tokens": inp, "output_tokens": out, "cache_read_input_tokens": read,
            "cache_creation_input_tokens": hour + five, "speed": speed,
            "cache_creation": {"ephemeral_1h_input_tokens": hour,
                               "ephemeral_5m_input_tokens": five}}


def cost_line(model, usd, start, use, session="s", split=True, searches=0):
    line = cost(usd, start, session=session, model=model)
    made = use["cache_creation"]
    known = {"costUSD": usd, "inputTokens": use["input_tokens"],
             "outputTokens": use["output_tokens"], "webSearchRequests": searches,
             "cacheReadInputTokens": use["cache_read_input_tokens"],
             "cacheCreationInputTokens": use["cache_creation_input_tokens"]}
    if split:
        known["cacheCreationEphemeral1hInputTokens"] = made["ephemeral_1h_input_tokens"]
        known["cacheCreationEphemeral5mInputTokens"] = made["ephemeral_5m_input_tokens"]
    line["modelUsage"] = {model: known}
    return line


class TestWeights(Sandbox):
    # Model, list price per million input tokens, share of it for a cache read.
    LIST = (("claude-fable-5-2", 8, 0.025), ("claude-fable-5", 10, 0.1),
            ("claude-opus-5-6", 4, 0.05), ("claude-opus-5-5[1m]", 4, 0.05),
            ("claude-opus-5", 5, 0.1), ("claude-sonnet-5-6", 2, 0.05),
            ("claude-sonnet-5", 2, 0.1), ("claude-haiku-4-5-20251001", 1, 0.1),
            ("claude-3-5-haiku-20241022", 0.8, 0.1))

    def test_every_mix_of_tokens_gives_the_list_price(self):
        mixes = (usage(inp=M, out=M), usage(read=90 * M, out=M), usage(hour=5 * M, read=M),
                 usage(five=5 * M, inp=M))
        for model, price, share in self.LIST:
            for mix in mixes:
                made = mix["cache_creation"]
                usd = price * (mix["input_tokens"] + 5 * mix["output_tokens"]
                               + share * mix["cache_read_input_tokens"]
                               + 1.25 * made["ephemeral_5m_input_tokens"]
                               + 2 * made["ephemeral_1h_input_tokens"]) / M
                line = cost_line(model, usd + 0.03, 1, mix, searches=3)
                record = archive.read_session(self.log("p", "s", [line]), rules.Context([]))
                prices = archive.derive_prices([record])
                self.assertAlmostEqual(archive.price_of(prices, model) * M, price, places=6)

    def test_a_guess_never_blurs_a_price_that_is_known(self):
        def record(split, session):
            # Written for five minutes, which the older line does not say.
            line = cost_line("claude-opus-5-6", 5.0, 1, usage(five=M), session, split)
            return archive.read_session(self.log("p", session, [line]), rules.Context([]))
        guessed, known = record(False, "a"), record(True, "b")
        self.assertAlmostEqual(archive.derive_prices([guessed])["claude-opus-5-6"] * M, 2.5)
        prices = archive.derive_prices([guessed, known])
        self.assertAlmostEqual(prices["claude-opus-5-6"] * M, 4.0)
        self.assertAlmostEqual(prices[archive.AVERAGE] * M, 4.0)

    def test_a_later_model_of_a_family_keeps_the_cheaper_reads(self):
        self.assertAlmostEqual(archive.weighted_tokens({"cache_read": 100}, "claude-opus-6"), 5)
        self.assertAlmostEqual(archive.weighted_tokens({"cache_read": 100}, "someone-else"), 10)


class TestSplitByKind(Work):
    def test_long_reading_and_new_writing_get_their_real_part(self):
        # Reading 100 M costs 20 $, writing 5 M for an hour 40 $.
        read = self.edit(self.a, model="claude-opus-5-6", usage=usage(read=100 * M, out=1))
        write = self.edit(self.b, model="claude-opus-5-6", usage=usage(hour=5 * M, out=1))
        total = usage(read=100 * M, hour=5 * M, out=2)
        s = self.session([read, write, cost_line("claude-opus-5-6", 60.0, 1, total)])
        booked = timeline.book(s, self.ctx, archive.derive_prices([s]))
        sums = {name: round(usd, 2) for (_, name), usd in booked.items()}
        self.assertEqual(sums, {"aurora": 20.0, "borealis": 40.0})

    def test_a_killed_process_costs_what_its_tokens_cost(self):
        lost = self.edit(self.a, model="claude-opus-5-6", usage=usage(read=100 * M))
        kept = self.edit(self.a, model="claude-opus-5-6", usage=usage(out=M))
        s = self.session([lost, kept, cost_line("claude-opus-5-6", 20.0, 2, usage(out=M))])
        archive.recompute([s], archive.derive_prices([s]))
        self.assertAlmostEqual(archive.value(s), 40.0, places=4)

    def test_fast_answers_cost_double_and_invent_nothing_missing(self):
        fast = self.edit(self.a, model="claude-opus-5-6", usage=usage(out=M, speed="fast"))
        slow = self.edit(self.b, model="claude-opus-5-6", usage=usage(out=M))
        s = self.session([fast, slow, cost_line("claude-opus-5-6", 60.0, 1, usage(out=2 * M))])
        prices = archive.derive_prices([s])
        self.assertAlmostEqual(archive.price_of(prices, "claude-opus-5-6") * M, 4.0)
        self.assertEqual(s["missing"], {})
        booked = timeline.book(s, self.ctx, prices)
        self.assertEqual({n: round(u, 2) for (_, n), u in booked.items()},
                         {"aurora": 40.0, "borealis": 20.0})

    def test_long_prompts_of_haiku_cost_five_times_as_much(self):
        long = self.edit(self.a, model="claude-haiku-5-5", usage=usage(inp=200_000))
        short = self.edit(self.b, model="claude-haiku-5-5", usage=usage(inp=100_000))
        s = self.session([long, short])
        raw = {n: u for (_, n), u in timeline.book(s, self.ctx, {"*": 1.0}).items()}
        self.assertAlmostEqual(raw["aurora"] / raw["borealis"], 10.0)


class TestOlderArchive(Work):
    """Sessions whose log is gone keep what they have; the rest is assumed."""

    def old(self, **kw):
        record = {"session": "old", "start_ms": 1, "usd": 30.0, "estimated": False,
                  "processes": {"1": 30.0}, "places": [[self.a, self.a]],
                  "models": {"claude-opus-5-6": {"usd": 30.0, "in": 0, "out": 0,
                                                 "cache_read": 100 * M, "cache_write": M}},
                  # As an older version left it: reads at a tenth.
                  "missing": {"claude-opus-5-6": 10.0 * M},
                  "segments": [{"t": 1, "n": 1, "log": 0, "write": {"0": 1},
                                "tokens": {"claude-opus-5-6": [0, 0, 200 * M, M]}},
                               {"t": 2, "n": 1, "log": 1, "write": {"0": 1},
                                "tokens": {"claude-opus-5-6": [0, 0, 0, M]}}]}
        record.update(kw)
        archive.archive_path().parent.mkdir(parents=True, exist_ok=True)
        archive.archive_path().write_text(json.dumps(record) + "\n", encoding="utf-8")
        archive.collect(ctx=self.ctx)
        return archive.read()[0]

    def test_the_main_log_wrote_for_an_hour_and_subagents_for_five_minutes(self):
        record = self.old()
        self.assertEqual(record["models"]["claude-opus-5-6"]["cache_write_1h"], M / 2)
        # In the log 200 M read, 1 M written for an hour, 1 M for five minutes;
        # in the cost line 100 M read and 1 M written, half of it each way.
        self.assertAlmostEqual(record["missing"]["claude-opus-5-6"],
                               (10 + 2 + 1.25 - 5 - 1 - 0.625) * M)

    def test_doing_it_twice_changes_nothing(self):
        first = self.old()
        archive.collect(ctx=self.ctx)
        self.assertEqual(archive.read()[0], first)

    def test_without_a_timeline_nothing_is_made_up(self):
        record = self.old(segments=None, missing=None, places=None)
        self.assertFalse(record.get("missing"))
        self.assertEqual(record["models"]["claude-opus-5-6"]["cache_write_1h"], M)


class TestWorkflowAgents(Work):
    def agent(self, *folder, lines, name="agent-1"):
        path = (self.claude / "projects" / "p" / "s" / "subagents").joinpath(*folder)
        path.mkdir(parents=True, exist_ok=True)
        (path / (name + ".jsonl")).write_text(
            "\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

    def test_agents_of_a_workflow_count_for_the_project_they_worked_in(self):
        self.agent("workflows", "wf_1", lines=[self.edit(self.b, out=900) for _ in range(3)])
        self.agent("workflows", "wf_1", name="journal", lines=[{"type": "result"}])
        s = self.session([self.edit(self.a, out=100), cost(28.0, 1, out=2800)])
        self.assertEqual(self.booked(s), {"aurora": 1.0, "borealis": 27.0})

    def test_the_journal_of_a_workflow_is_no_agent_at_work(self):
        self.agent("workflows", "wf_1", lines=[self.edit(self.b)])
        self.agent("workflows", "wf_1", name="journal", lines=[{"type": "result"}])
        self.assertEqual(live._subagents("s"), 1)


class TestCopiedAnswers(Work):
    """A branch, and a new session after a full context, begin with a copy of
    the conversation before."""

    def collect(self):
        archive.collect(ctx=self.ctx)
        return {r["session"]: r for r in archive.read()}

    @staticmethod
    def derived(session, before, via="fork"):
        return {"type": "derived-from", "v": 1, "sessionId": session,
                "sessions": [{"type": "claude_code_session", "id": before, "via": via}]}

    def test_a_killed_branch_does_not_bring_the_old_work_again(self):
        old = [self.edit(self.a, out=1000) for _ in range(4)]
        self.log("p", "one", old + [cost(20.0, 1, session="one", out=4000)])
        # The name sorts before the original on purpose.
        self.log("p", "branch", [self.derived("branch", "one")] + old
                 + [self.edit(self.b, out=1000)])
        found = self.collect()
        self.assertAlmostEqual(archive.value(found["one"]), 20.0)
        self.assertAlmostEqual(archive.value(found["branch"]), 5.0)
        self.assertEqual(self.booked(found["branch"]), {"borealis": 5.0})

    def test_the_new_part_lands_on_its_own_day(self):
        old = [self.edit(self.a, out=1000, when=at(16)) for _ in range(4)]
        self.log("p", "one", old + [cost(20.0, 1, session="one", out=4000)])
        # After a full context only the end is copied, and the counter goes on.
        self.log("p", "two", old[2:] + [self.edit(self.b, out=1000, when=at(20)),
                                        cost(25.0, 1, session="two", out=5000)])
        found = self.collect()
        prices = archive.derive_prices(found.values())
        self.assertEqual({k: round(v, 6) for k, v in
                          timeline.per_day(found["two"], prices).items()},
                         {date(2026, 9, 20): 5.0})
        self.assertAlmostEqual(sum(archive.value(r) for r in found.values()), 25.0)

    def test_what_was_copied_stays_known_when_the_first_log_is_gone(self):
        old = [self.edit(self.a, out=1000) for _ in range(4)]
        first = self.log("p", "one", old + [cost(20.0, 1, session="one", out=4000)])
        lines = [self.derived("two", "one")] + old + [self.edit(self.b, out=1000)]
        self.log("p", "two", lines)
        self.collect()
        first.unlink()
        self.log("p", "two", lines + [self.edit(self.b, out=1000)])
        self.assertAlmostEqual(archive.value(self.collect()["two"]), 10.0)

    def test_a_branch_without_an_answer_of_its_own_costs_nothing(self):
        old = [self.edit(self.a, out=1000)]
        self.log("p", "one", old + [cost(5.0, 1, session="one", out=1000)])
        self.log("p", "two", [self.derived("two", "one")] + old)
        self.assertEqual(set(self.collect()), {"one"})

    def test_an_archive_that_counted_a_copy_is_corrected(self):
        old = [self.edit(self.a, out=1000) for _ in range(4)]
        self.log("p", "one", old + [cost(20.0, 1, session="one", out=4000)])
        self.log("p", "two", [self.derived("two", "one")] + old + [self.edit(self.b, out=1000)])
        self.collect()
        records = archive.read()
        for r in records:
            r.pop("copied", None)
            if r["session"] == "two":
                r["models"]["claude-opus-5"]["out"] = 5000
        archive.archive_path().write_text("".join(json.dumps(r) + "\n" for r in records),
                                          encoding="utf-8")
        state = json.loads(archive.state_path().read_text(encoding="utf-8"))
        archive.state_path().write_text(json.dumps({k: v[:3] + [2] for k, v in state.items()}),
                                        encoding="utf-8")
        self.assertAlmostEqual(archive.value(self.collect()["two"]), 5.0)


class TestYearlyInvoice(unittest.TestCase):
    YEAR = [{"date": "2026-01-10", "amount": 200.0, "plan": "Pro", "months": 12}]

    def test_a_year_paid_ahead_costs_its_amount_once(self):
        days = [date.fromordinal(date(2026, 1, 10).toordinal() + n) for n in range(365)]
        self.assertAlmostEqual(sum(inv.fee_for_day(d, self.YEAR)[0] for d in days), 200.0)

    def test_the_plan_price_waits_until_the_year_is_over(self):
        pricing = inv.Pricing({"Pro": 20})
        self.assertFalse(inv.fee_for_day(date(2026, 12, 31), self.YEAR, pricing)[1])
        self.assertTrue(inv.fee_for_day(date(2027, 1, 10), self.YEAR, pricing)[1])

    def test_no_invoice_is_missing_during_the_year(self):
        result = {"projects": [], "api_usd_total": 0,
                  "subscription": {"paid": 0, "assigned": 0, "unused": 0}}
        for day, ok in ((date(2026, 12, 1), True), (date(2027, 1, 13), False)):
            found = checks.run(result, self.YEAR, today=day, currency="USD")
            self.assertEqual(all(f["ok"] for f in found), ok, found)

    def test_odd_values_mean_one_month(self):
        for months in (0, -3, "12", True, None):
            entry = dict(self.YEAR[0], months=months)
            self.assertAlmostEqual(inv.daily_fee(date(2026, 1, 11), [entry]), 200 / 30)


class TestWholePeriod(Sandbox):
    INVOICES = [{"date": "2026-08-01", "amount": 93.0, "plan": "Max 5x"},
                {"date": "2026-09-01", "amount": 90.0, "plan": "Max 5x"},
                {"date": "2026-10-01", "amount": 93.0, "plan": "Max 5x"}]

    def sub(self, today=None, **kw):
        app, records = self.repo("app"), []
        for day in (10, 20):
            ms = int(datetime(2026, 9, day, 12).timestamp() * 1000)
            records.append({"session": str(day), "start_ms": ms, "usd": 10, "cwd": {app: 1}})
        return attribution.evaluate(records, rules.Context([]), self.INVOICES,
                                    today=today or date(2026, 11, 5), **kw)["subscription"]

    def test_a_month_asked_for_costs_the_month(self):
        sub = self.sub(start="2026-09-01", end="2026-09-30")
        self.assertEqual((sub["paid"], sub["unused"]), (90.0, 84.0))

    def test_a_month_without_work_is_unused_as_a_whole(self):
        sub = self.sub(start="2026-10-01", end="2026-10-31")
        self.assertEqual((sub["paid"], sub["unused"]), (96.1, 96.1))

    def test_the_future_and_the_time_before_the_first_invoice_cost_nothing(self):
        sub = self.sub(start="2026-07-01", end="2026-12-31", today=date(2026, 9, 30))
        self.assertEqual(sub["paid"], 183.0)

    def test_without_a_period_days_off_since_the_last_work_count(self):
        self.assertEqual(self.sub(today=date(2026, 9, 25))["paid"], 48.0)


class TestCompare(unittest.TestCase):
    def test_the_plans_stand_to_each_other_as_published(self):
        rates = daily_rates.derive({"Ultra": 100.0})
        self.assertEqual((rates["Max 20x"], rates["Max 5x"], rates["Pro"]), (100.0, 50.0, 10.0))

    def test_a_week_has_as_many_working_days_as_were_worked(self):
        rows = compare.weeks_per_plan(5000.0, {"Max 20x": 100.0}, days_per_week=5)
        self.assertEqual((rows["Max 20x"]["weeks"], rows["Max 5x"]["weeks"]), (10.0, 20.0))

    def test_working_days_per_week_come_from_the_sessions(self):
        def record(day):
            return {"start_ms": int(datetime(2026, 9, day, 12).timestamp() * 1000), "usd": 1}
        # Two weeks, Monday to Friday.
        worked = [record(d) for d in (7, 8, 9, 10, 11, 14, 15, 16, 17, 18)]
        self.assertAlmostEqual(daily_rates.working_days(worked), 5.0)
        self.assertEqual(daily_rates.working_days([record(7)]), 1.0)
        self.assertEqual(daily_rates.working_days([]), 7.0)


class TestOtherMachine(Work):
    def test_every_spelling_of_a_model_finds_its_price(self):
        entry = {"project": "aurora", "models": {"claude-opus-5-6[1m]": {"out": M},
                                                 "claude-haiku-4-5-20251001": {"out": M}}}
        prices = {"claude-opus-5-6": 4 / M, "claude-haiku-4-5": 1 / M, "*": 3 / M}
        valued = other_machines.value([entry], prices)[0]
        self.assertEqual((valued["usd"], valued["without_own_price"]), (25.0, []))

    def test_the_work_of_a_killed_process_goes_along(self):
        lost = self.edit(self.a, model="claude-opus-5-6", usage=usage(out=M))
        kept = self.edit(self.a, model="claude-opus-5-6", usage=usage(hour=M))
        s = self.session([lost, kept, cost_line("claude-opus-5-6", 8.0, 2, usage(hour=M))])
        entry, = other_machines.export([s], "laptop", lambda r: {"aurora": 1.0})
        valued = other_machines.value([entry], {"claude-opus-5-6": 4 / M})[0]
        self.assertAlmostEqual(valued["usd"], 28.0)


if __name__ == "__main__":
    unittest.main()
