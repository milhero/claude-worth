"""The running session in the status line: which project, and what it adds."""

import json
import os
import time
import unittest

from ccsl import (archive, daily_rates, project_costs, refresh, rules, session_project,
                  timeline)
from tests.helpers import Sandbox, answer, cost


class Live(Sandbox):
    def setUp(self):
        super().setUp()
        self.a, self.b = self.repo("code", "aurora"), self.repo("code", "borealis")
        self.ctx = rules.Context([])
        self.transcript = self.log("p", "s", [])
        self.transcript.write_text("", encoding="utf-8")
        self.n = 0

    def write(self, *lines):
        with self.transcript.open("a", encoding="utf-8") as f:
            for line in lines:
                self.n += 1
                f.write(json.dumps(dict(line, requestId="r{}".format(self.n))) + "\n")

    def edit(self, repo):
        return answer(cwd=str(self.home), file_path=repo + "/src/x.py")

    def command(self, repo, text="ls {}/docs"):
        return answer(cwd=str(self.home), command=text.format(repo))

    def shown(self, session="s", cwd=None):
        return session_project.determine(session, cwd or str(self.home), str(self.home),
                                         rules.Context([]), transcript=str(self.transcript))


class TestFollowing(Live):
    def test_started_in_the_home_folder_the_line_still_changes_with_the_work(self):
        self.write(*[self.edit(self.a) for _ in range(30)])
        self.assertEqual(self.shown(), "aurora")
        self.write(self.edit(self.b))
        self.assertEqual(self.shown(), "borealis")
        self.write(self.edit(self.a))
        self.assertEqual(self.shown(), "aurora")

    def test_a_glance_does_not_change_the_line(self):
        self.write(self.edit(self.a))
        self.shown()
        self.write(self.command(self.b))
        self.assertEqual(self.shown(), "aurora")

    def test_repeated_commands_do(self):
        self.write(self.edit(self.a))
        self.shown()
        for _ in range(5):
            self.write(self.command(self.b, "cd {} && make"))
            last = self.shown()
        self.assertEqual(last, "borealis")

    def test_redrawing_without_news_changes_nothing(self):
        self.write(self.edit(self.a))
        for _ in range(5):
            self.assertEqual(self.shown(), "aurora")

    def test_standing_in_a_directory_does_not_outweigh_the_work_elsewhere(self):
        self.write(answer(cwd=self.a, file_path=self.a + "/x.py"))
        self.assertEqual(self.shown(cwd=self.a), "aurora")
        for _ in range(40):
            self.write(answer(cwd=self.a, command="cd {} && make".format(self.b)))
            last = self.shown(cwd=self.a)
        self.assertEqual(last, "borealis")

    def test_only_new_lines_are_read(self):
        self.write(*[self.edit(self.a) for _ in range(3)])
        self.shown()
        state = session_project.read_state("s")
        self.assertEqual(state["at"], self.transcript.stat().st_size)
        # A half-written last line is left for the next time.
        with self.transcript.open("a", encoding="utf-8") as f:
            f.write('{"type": "assistant", "mess')
        self.shown()
        self.assertEqual(session_project.read_state("s")["at"], state["at"])

    def test_a_shorter_transcript_is_read_from_the_start(self):
        self.write(*[self.edit(self.a) for _ in range(5)])
        self.shown()
        self.transcript.write_text("", encoding="utf-8")
        self.write(self.edit(self.b))
        self.assertEqual(self.shown(), "borealis")

    def test_sessions_do_not_overwrite_each_other(self):
        self.write(self.edit(self.a))
        self.shown("one")
        self.shown("two")
        self.assertEqual({p.name for p in session_project.states_dir().glob("*.json")},
                         {"one.json", "two.json"})

    def test_a_session_id_never_leaves_the_folder(self):
        self.write(self.edit(self.a))
        self.shown("../../evil")
        self.assertEqual([p.parent for p in self.data.rglob("*evil*")],
                         [session_project.states_dir()])

    def test_old_states_are_cleaned_up(self):
        folder = session_project.states_dir()
        folder.mkdir(parents=True)
        for i in range(session_project.MAX_SESSIONS + 10):
            (folder / "s{:03d}.json".format(i)).write_text("{}", encoding="utf-8")
            os.utime(folder / "s{:03d}.json".format(i), (1000 + i, 1000 + i))
        self.write(self.edit(self.a))
        self.shown("new")
        left = sorted(p.stem for p in folder.glob("*.json"))
        self.assertEqual(len(left), session_project.MAX_SESSIONS)
        self.assertIn("new", left)
        self.assertNotIn("s000", left)

    def test_the_project_remembered_by_the_version_before_still_counts(self):
        self.data.mkdir(parents=True, exist_ok=True)
        (self.data / "sessions.json").write_text('{"s": "aurora"}', encoding="utf-8")
        self.assertEqual(self.shown(), "aurora")


class TestPortions(Live):
    def test_the_answer_does_not_depend_on_how_often_the_line_was_drawn(self):
        import random
        rnd = random.Random(7)
        for _ in range(60):
            lines = []
            for i in range(40):
                repo = rnd.choice((self.a, self.a, self.b))
                when = "2026-09-{}T10:00:{:02d}.000Z".format(16 + i // 20, i)
                kind = rnd.choice(("edit", "command", "text"))
                lines.append(answer(cwd=rnd.choice((str(self.home), self.a)), when=when,
                                    file_path=repo + "/x.py" if kind == "edit" else None,
                                    command="ls {}/docs".format(repo) if kind == "command" else None,
                                    request="q{}".format(i)))
            whole = timeline.follow(lines, self.ctx)
            state, i = None, 0
            while i < len(lines):
                step = rnd.randint(1, 6)
                state = timeline.follow(lines[i:i + step], self.ctx, state)
                i += step
            self.assertEqual(state["scores"], whole["scores"])
            # On a tie the line stays with what it showed.
            now = timeline._advance(state["scores"], timeline.gains(
                state["run"]["data"], state["places"], self.ctx))
            self.assertEqual(now[state["name"]], now[whole["name"]])


class TestRunningTotal(Live):
    def summary(self, usd, sessions=None, generated="g1", name="aurora"):
        project_costs.summary_path().parent.mkdir(parents=True, exist_ok=True)
        project_costs.summary_path().write_text(json.dumps({
            "generated": generated, "sessions": sessions or {},
            "projects": [{"name": name, "api_usd": usd}, {"name": "borealis", "api_usd": 50.0}]}),
            encoding="utf-8")

    def total(self, name, usd, session="s"):
        entry = project_costs.running(name, session, usd)
        return entry and entry.get("usd")

    def test_a_new_session_adds_what_it_costs(self):
        self.summary(100.0)
        self.assertAlmostEqual(self.total("aurora", 2.0), 102.0)
        self.assertAlmostEqual(self.total("aurora", 3.5), 103.5)

    def test_after_a_change_each_project_keeps_its_own_part(self):
        self.summary(100.0)
        self.total("aurora", 30.0)
        self.assertAlmostEqual(self.total("borealis", 31.0), 51.0)
        self.assertAlmostEqual(self.total("aurora", 33.0), 132.0)

    def test_what_the_summary_already_contains_is_not_added_again(self):
        self.summary(100.0, {"s": {"aurora": 20.0, "borealis": 10.0}})
        self.assertAlmostEqual(self.total("aurora", 32.0), 102.0)

    def test_a_new_summary_takes_over_what_was_added(self):
        self.summary(100.0)
        self.total("aurora", 5.0)
        self.summary(105.0, {"s": {"aurora": 5.0}}, generated="g2")
        self.assertAlmostEqual(self.total("aurora", 5.0), 105.0)
        self.assertAlmostEqual(self.total("aurora", 6.0), 106.0)

    def test_a_counter_that_starts_again_adds_from_zero(self):
        self.summary(100.0)
        self.total("aurora", 40.0)
        self.assertAlmostEqual(self.total("aurora", 1.0), 141.0)

    def test_a_missing_summary_shows_no_total(self):
        self.assertIsNone(self.total("aurora", 5.0))
        self.assertEqual(project_costs.running("aurora", "s", 5.0)["name"], "aurora")


class TestHowOften(Sandbox):
    def test_the_archive_is_updated_as_often_as_it_is_cheap(self):
        self.data.mkdir(parents=True, exist_ok=True)
        stamp = self.data / "collect.stamp"
        for took, minutes, due in ((1, 14, False), (1, 16, True), (60, 25, False), (60, 35, True),
                                   (9999, 300, False), (9999, 370, True)):
            stamp.write_text("0 {}".format(took), encoding="utf-8")
            then = time.time() - minutes * 60
            os.utime(stamp, (then, then))
            self.assertEqual(refresh.collect_due(), due, (took, minutes))

    def test_the_run_notes_how_long_it_took(self):
        refresh.collect_if_due({"cost_tracking": True}, collect=lambda: time.sleep(0.01))
        self.assertGreaterEqual(float((self.data / "collect.stamp").read_text().split()[1]), 0.01)

    def test_logs_still_to_be_read_again_come_with_the_next_run(self):
        refresh.collect_if_due({"cost_tracking": True}, collect=lambda: {"waiting": 3})
        then = time.time() - 130
        os.utime(self.data / "collect.stamp", (then, then))
        self.assertTrue(refresh.collect_due())


class TestRates(Sandbox):
    def test_a_long_session_is_no_single_working_day(self):
        repo = self.repo("code", "aurora")
        lines = [answer(out=100, cwd=repo, when="2026-09-{}T12:00:00.000Z".format(d),
                        request="r{}".format(d)) for d in (16, 17, 18, 19)]
        record = archive.read_session(self.log("p", "s", lines + [cost(80.0, 1, out=400)]),
                                      rules.Context([]))
        rates = daily_rates.measured([record], [{"date": "2026-09-01", "amount": 90,
                                                 "plan": "Max 5x"}], {"*": 0.001})
        self.assertAlmostEqual(rates["Max 5x"], 20.0)


if __name__ == "__main__":
    unittest.main()
