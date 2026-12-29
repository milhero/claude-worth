"""Rules that give a whole session to a project, wherever its files lie."""

from ccsl import archive, attribution, rules, session_project
from tests.helpers import Sandbox, answer, cost


class TestSessionRules(Sandbox):
    def setUp(self):
        super().setUp()
        self.other = self.repo("code", "other")
        self.hub = self.root / "Hub - Game"
        self.hub.mkdir()
        self.hub = str(self.hub).replace("\\", "/")
        self.scratch = str(self.root).replace("\\", "/") + "/app/x/scratch-2026-12-29-abc"

    def ctx(self, **more):
        return rules.Context([
            dict({"prefix": self.hub, "project": "Game", "rank": "project",
                  "sessions": True}, **more),
            {"prefix": "*/scratch-2026-12-29-abc", "project": "Game", "rank": "project",
             "sessions": True}])

    def record(self, start, ctx):
        """A session started in `start` whose work is all in another repository."""
        lines = [answer(cwd=start, request="r0")]
        lines += [answer(cwd=start, file_path=self.other + "/src/a.py", request="r%d" % n)
                  for n in range(1, 6)]
        return archive.read_session(self.log("p", "s", lines + [cost(6.0, 1)]), ctx)

    def names(self, start, ctx):
        booked = attribution.bookings(self.record(start, ctx), ctx, {"*": 1.0})
        self.assertAlmostEqual(sum(booked.values()), 6.0)
        return {name for _, name in booked}

    def test_session_started_in_the_folder_counts_as_a_whole(self):
        self.assertEqual(self.names(self.hub, self.ctx()), {"Game"})

    def test_a_folder_named_by_its_end(self):
        self.assertEqual(self.names(self.scratch, self.ctx()), {"Game"})
        ctx = self.ctx()
        self.assertEqual(ctx.classify(self.scratch + "/deep/er"), ("Game", "project"))
        # A longer name is another folder.
        self.assertEqual(ctx.classify(self.scratch + "def")[1], "neutral")

    def test_without_the_switch_the_files_decide(self):
        self.assertEqual(self.names(self.hub, self.ctx(sessions=False)), {"other"})

    def test_sessions_started_elsewhere_are_untouched(self):
        self.assertEqual(self.names(self.other, self.ctx()), {"other"})

    def test_old_records_without_a_timeline(self):
        record = self.record(self.hub, self.ctx())
        record.pop("segments")
        self.assertEqual(attribution.session_shares(record, self.ctx()), {"Game": 1.0})

    def test_the_status_line_agrees(self):
        transcript = self.log("p", "t", [answer(cwd=self.hub, file_path=self.other + "/a.py")])
        self.assertEqual(session_project.determine(
            "t", self.other, self.hub, self.ctx(), transcript=str(transcript)), "Game")

    def test_a_neutral_or_nameless_rule_gives_nothing(self):
        ctx = rules.Context([{"prefix": self.hub, "sessions": True, "rank": "neutral"}])
        self.assertIsNone(ctx.session_project(self.hub))
        self.assertIsNone(ctx.session_project(None))
