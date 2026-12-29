"""Cost is booked per answer: on its day, at its price, to its project."""

import json
import unittest
from datetime import date, datetime

from ccsl import archive, attribution, rules, timeline
from tests.helpers import Sandbox, answer, cost

PRICES = {"claude-opus-5": 0.001, "claude-haiku-5": 0.0001, "*": 0.001}


def at(day, hour=12, minute=0):
    return datetime(2026, 9, day, hour, minute).astimezone().isoformat()


class Work(Sandbox):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.repo("code", "aurora"), self.repo("code", "borealis")
        self.ctx = rules.Context([])
        self.n = 0

    def step(self, out=100, **kw):
        """One answer with its own request id."""
        self.n += 1
        kw.setdefault("cwd", str(self.home))
        kw.setdefault("when", at(16, 10, self.n % 60))
        return answer(out=out, request="r{}".format(self.n), **kw)

    def edit(self, repo, out=100, **kw):
        return self.step(out, file_path=repo + "/src/app.py", **kw)

    def session(self, lines, subagents=()):
        main = self.log("p", "s", lines)
        for i, sub in enumerate(subagents):
            path = main.with_suffix("") / "subagents" / "agent-{}.jsonl".format(i)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(json.dumps(x) for x in sub) + "\n", encoding="utf-8")
        record = archive.read_session(main, self.ctx)
        archive.settle_processes([record])
        archive.recompute([record], PRICES)
        return record

    def booked(self, record, ctx=None):
        """{project: dollars}, all days together."""
        sums = {}
        for (_, name), usd in timeline.book(record, ctx or self.ctx, PRICES).items():
            sums[name] = round(sums.get(name, 0) + usd, 6)
        return sums


class TestSegments(Work):
    def test_the_same_place_on_the_same_day_is_one_segment(self):
        s = self.session([self.edit(self.a), self.edit(self.a), self.edit(self.a)])
        self.assertEqual(len(s["segments"]), 1)
        self.assertEqual(s["segments"][0]["n"], 3)

    def test_another_repository_or_another_day_starts_a_new_one(self):
        s = self.session([self.edit(self.a), self.edit(self.b), self.edit(self.b, when=at(17))])
        self.assertEqual(len(s["segments"]), 3)

    def test_plain_text_belongs_to_the_segment_around_it(self):
        s = self.session([self.edit(self.a), self.step(), self.step(), self.edit(self.a)])
        self.assertEqual([x["n"] for x in s["segments"]], [4])

    def test_one_request_in_several_lines_counts_its_tokens_once(self):
        first = self.edit(self.a, out=50)
        second = dict(self.edit(self.a, out=50), requestId=first["requestId"])
        s = self.session([first, second])
        self.assertEqual(s["segments"][0]["n"], 1)
        self.assertEqual(s["segments"][0]["tokens"]["claude-opus-5"][1], 50)

    def test_no_file_name_ends_up_in_the_archive(self):
        s = self.session([self.edit(self.a), self.step(command="cat {}/secret.txt".format(self.a))])
        self.assertNotIn("app.py", json.dumps(s))
        self.assertNotIn("secret.txt", json.dumps(s))


class TestBooking(Work):
    def test_the_sum_is_exactly_the_session(self):
        s = self.session([self.edit(self.a), self.edit(self.b), self.step(), cost(7.5, 1, out=300)])
        self.assertAlmostEqual(sum(self.booked(s).values()), 7.5, places=5)

    def test_each_day_gets_what_was_done_on_it(self):
        s = self.session([self.edit(self.a, out=100, when=at(16)),
                          self.edit(self.a, out=300, when=at(19)), cost(8.0, 1, out=400)])
        days = {day: round(usd, 4) for (day, _), usd in
                timeline.book(s, self.ctx, PRICES).items()}
        self.assertEqual(days, {date(2026, 9, 16): 2.0, date(2026, 9, 19): 6.0})

    def test_cost_decides_not_output(self):
        # Little text, but a large context read again: that is what costs.
        usage = {"output_tokens": 10, "cache_read_input_tokens": 100000}
        lines = [self.edit(self.a, usage=usage) for _ in range(3)]
        lines += [self.edit(self.b, out=1000) for _ in range(3)]
        booked = self.booked(self.session(lines))
        self.assertAlmostEqual(booked["aurora"] / booked["borealis"], 10050 / 5000, places=3)

    def test_every_model_counts_at_its_own_price(self):
        lines = [self.edit(self.a) for _ in range(3)]
        lines += [self.edit(self.b, model="claude-haiku-5") for _ in range(3)]
        booked = self.booked(self.session(lines))
        self.assertAlmostEqual(booked["aurora"] / booked["borealis"], 10.0, places=3)

    def test_a_glance_elsewhere_is_no_change_of_project(self):
        lines = [self.edit(self.a) for _ in range(4)]
        lines += [self.step(command="ls {}/docs".format(self.b))]
        lines += [self.edit(self.a) for _ in range(4)]
        self.assertEqual(set(self.booked(self.session(lines))), {"aurora"})

    def test_real_work_elsewhere_is_booked_from_its_first_answer(self):
        lines = [self.edit(self.a) for _ in range(5)] + [self.edit(self.b) for _ in range(5)]
        booked = self.booked(self.session(lines))
        self.assertAlmostEqual(booked["aurora"], booked["borealis"], places=6)

    def test_commands_alone_can_carry_a_change(self):
        lines = [self.edit(self.a) for _ in range(4)]
        lines += [self.step(command="cd {} && make".format(self.b)) for _ in range(8)]
        booked = self.booked(self.session(lines))
        self.assertAlmostEqual(booked["borealis"] / booked["aurora"], 2.0, places=3)

    def test_a_rule_added_later_applies_to_the_archive(self):
        s = self.session([self.edit(self.a) for _ in range(3)])
        later = rules.Context([{"prefix": self.a, "project": "Northern lights",
                                "rank": "project"}])
        self.assertEqual(set(self.booked(s, later)), {"Northern lights"})

    def test_notes_count_only_without_a_project(self):
        notes = str(self.home / "notes")
        ctx = rules.Context([{"prefix": notes, "project": "Notes", "rank": "secondary"}])
        self.assertEqual(set(self.booked(self.session([self.edit(notes)] * 3), ctx)), {"Notes"})
        mixed = [self.edit(self.a)] + [self.edit(notes) for _ in range(6)]
        self.assertEqual(set(self.booked(self.session(mixed), ctx)), {"aurora"})

    def test_nothing_recognised_stays_unassigned(self):
        self.assertEqual(set(self.booked(self.session([self.step(), self.step()]))),
                         {attribution.UNASSIGNED})

    def test_a_subagent_without_places_works_for_the_project_that_started_it(self):
        lines = [self.edit(self.a, when=at(16, 10, m)) for m in range(5)]
        lines += [self.edit(self.b, when=at(16, 11, m)) for m in range(5)]
        sub = [self.step(when=at(16, 11, 30), out=500)]
        booked = self.booked(self.session(lines, [sub]))
        self.assertAlmostEqual(booked["borealis"] / booked["aurora"], 2.0, places=3)


class TestSubagentLogs(Work):
    def test_an_empty_log_in_between_doubles_nothing(self):
        main = self.log("p", "s", [self.edit(self.a, out=100)])
        folder = main.with_suffix("") / "subagents"
        folder.mkdir(parents=True)
        (folder / "agent-0.jsonl").write_text("", encoding="utf-8")
        (folder / "agent-1.jsonl").write_text(json.dumps(self.edit(self.b, out=100)) + "\n",
                                              encoding="utf-8")
        s = archive.read_session(main, self.ctx)
        self.assertEqual([x["log"] for x in s["segments"]], [0, 2])


class TestMissingCost(Work):
    """A process that gets killed writes no cost line. Its tokens are in the log."""

    def test_work_of_a_killed_process_is_added_from_its_tokens(self):
        # 4000 tokens in the log, the cost line of the resumed process knows 1000.
        lines = [self.edit(self.a, out=1000) for _ in range(4)] + [cost(5.0, 2, out=1000)]
        s = self.session(lines)
        self.assertAlmostEqual(s["usd"], 5.0)
        self.assertAlmostEqual(archive.value(s), 5.0 + 3000 * 5 * 0.001)
        self.assertAlmostEqual(sum(self.booked(s).values()), 20.0, places=5)

    def test_a_complete_cost_line_adds_nothing(self):
        s = self.session([self.edit(self.a, out=1000), cost(5.0, 1, out=1000)])
        self.assertAlmostEqual(archive.value(s), 5.0)

    def test_the_suffix_for_large_contexts_is_the_same_model(self):
        s = self.session([self.edit(self.a, out=1000),
                          cost(5.0, 1, out=1000, model="claude-opus-5[1m]")])
        self.assertAlmostEqual(archive.value(s), 5.0)
        self.assertEqual(archive.base_model("claude-haiku-4-5-20251001"), "claude-haiku-4-5")

    def test_prices_are_shared_between_the_spellings_of_a_model(self):
        measured = {"models": {"m[1m]": {"usd": 10.0, "out": 1000}}}
        self.assertAlmostEqual(archive.price_of(archive.derive_prices([measured]), "m"), 0.002)


class TestEvaluate(Work):
    def test_the_report_uses_days_and_projects_of_the_answers(self):
        lines = [self.edit(self.a, when=at(16)) for _ in range(3)]
        lines += [self.edit(self.b, when=at(20)) for _ in range(3)]
        s = self.session(lines + [cost(6.0, 1, out=600)])
        result = attribution.evaluate([s], self.ctx, [], prices=PRICES)
        self.assertEqual({p["name"]: p["api_usd"] for p in result["projects"]},
                         {"aurora": 3.0, "borealis": 3.0})
        self.assertEqual(result["period"]["active_days"], 2)
        late = attribution.evaluate([s], self.ctx, [], prices=PRICES, start="2026-09-20",
                                    end="2026-09-20")
        self.assertEqual([p["name"] for p in late["projects"]], ["borealis"])
        self.assertAlmostEqual(late["projects"][0]["compute_h"], 0.0)

    def test_what_came_from_tokens_is_told_apart(self):
        lines = [self.edit(self.a, out=1000) for _ in range(4)] + [cost(5.0, 2, out=1000)]
        result = attribution.evaluate([self.session(lines)], self.ctx, [], prices=PRICES)
        self.assertEqual(result["projects"][0]["recomputed_usd"], 15.0)
        self.assertEqual(result["projects"][0]["api_usd"], 20.0)

    def test_sessions_archived_before_still_count_as_before(self):
        old = {"session": "o", "start_ms": int(datetime(2026, 9, 1, 12).timestamp() * 1000),
               "usd": 4.0, "cwd": {self.a: 3}, "paths": {self.b: 1}}
        result = attribution.evaluate([old], self.ctx, [], prices=PRICES)
        self.assertEqual({p["name"]: p["api_usd"] for p in result["projects"]},
                         {"aurora": 3.0, "borealis": 1.0})


class TestUpgrade(Work):
    def test_logs_read_by_an_older_version_are_read_again(self):
        self.log("p", "s", [self.edit(self.a), cost(1.0, 1, session="s")])
        archive.collect(ctx=self.ctx)
        records = archive.read()
        for r in records:
            for key in ("segments", "places", "missing"):
                r.pop(key, None)
        archive.archive_path().write_text("".join(json.dumps(r) + "\n" for r in records),
                                          encoding="utf-8")
        state = json.loads(archive.state_path().read_text(encoding="utf-8"))
        archive.state_path().write_text(json.dumps({k: v[:3] for k, v in state.items()}),
                                        encoding="utf-8")
        self.assertEqual(archive.collect(ctx=self.ctx)["replaced"], 1)
        self.assertEqual(len(archive.read()[0]["segments"]), 1)
        self.assertEqual(archive.collect(ctx=self.ctx)["replaced"], 0)

    def test_the_second_read_can_be_spread_over_several_runs(self):
        for name in ("one", "two", "three"):
            self.log("p", name, [self.edit(self.a), cost(1.0, 1, session=name)])
        archive.collect(ctx=self.ctx)
        state = json.loads(archive.state_path().read_text(encoding="utf-8"))
        archive.state_path().write_text(json.dumps({k: v[:3] for k, v in state.items()}),
                                        encoding="utf-8")
        first = archive.collect(ctx=self.ctx, again_seconds=0)
        self.assertEqual((first["again"], first["waiting"]), (1, 2))
        self.assertEqual(archive.collect(ctx=self.ctx, again_seconds=0)["waiting"], 1)
        self.assertEqual(archive.collect(ctx=self.ctx)["waiting"], 0)


if __name__ == "__main__":
    unittest.main()
