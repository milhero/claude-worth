"""Folders that belong to a main project are shown and summed under it."""

import json
import unittest

from ccsl import attribution, families, project_costs, refresh, report, rules
from tests.test_timeline import PRICES, Work


class Family(Work):
    def setUp(self):
        super().setUp()
        self.records = []

    def folder(self, name):
        path = self.home / name
        path.mkdir(parents=True, exist_ok=True)
        return str(path).replace("\\", "/")

    def repository(self, name, origin=None):
        path = self.folder(name)
        (self.home / name / ".git").mkdir(exist_ok=True)
        if origin:
            (self.home / name / ".git" / "config").write_text(
                '[core]\n\tbare = false\n[remote "origin"]\n\turl = {}\n'.format(origin),
                encoding="utf-8")
        return path

    def work(self, *steps):
        """One session: (folder, tokens) in order, six answers each."""
        lines = [self.edit(place, out=out // 6) for place, out in steps for _ in range(6)]
        record = self.session(lines)
        record["session"] = "s{}".format(len(self.records))
        self.records.append(record)

    def links(self, user_rules=(), before=None):
        ctx = rules.Context(list(user_rules), roots=[str(self.home)])
        return families.find(self.records, ctx, PRICES, user_rules, before)

    def parents(self, *args, **kw):
        return {child: link["parent"] for child, link in self.links(*args, **kw).items()}


class TestFinding(Family):
    def test_a_clone_of_a_local_repository_belongs_to_it(self):
        site = self.repository("site-of-mine")
        rework = self.repository("rework", origin=site)
        self.work((site, 900))
        self.work((rework, 300))
        self.assertEqual(self.links()["rework"], {"parent": "site-of-mine", "why": "clone"})

    def test_two_copies_of_the_same_remote_belong_together(self):
        one = self.repository("engine", origin="git@github.com:me/engine.git")
        two = self.repository("spare", origin="https://user:secret@github.com/me/engine")
        self.work((one, 900))
        self.work((two, 300))
        self.assertEqual(self.parents(), {"spare": "engine"})
        self.assertNotIn("secret", json.dumps(self.links()))

    def test_a_clone_lying_inside_another_project_does_not_move_it(self):
        plugin = self.repository("plugin", origin="git@github.com:me/plugin.git")
        # Outside every project root, like a service with a home of its own.
        server = str(self.root / "srv" / "game").replace("\\", "/")
        clone = self.root / "srv" / "game" / "plugins" / "plugin" / ".git"
        clone.mkdir(parents=True)
        (clone / "config").write_text(
            '[remote "origin"]\n\turl = git@github.com:me/plugin.git\n', encoding="utf-8")
        self.work((plugin, 900))
        self.work((server + "/plugins/plugin", 60))
        self.work((server + "/world", 60))
        rule = {"prefix": server, "project": "Game server", "rank": "project"}
        self.assertEqual(self.parents([rule]), {})

    def test_a_folder_named_after_the_main_folder_belongs_to_it(self):
        self.work((self.repository("engine"), 900))
        self.work((self.folder("engine-packages"), 90))
        self.assertEqual(self.links()["engine-packages"],
                         {"parent": "engine", "why": "folder"})

    def test_a_common_word_counts_only_with_common_sessions(self):
        engine, bench = self.repository("handwriting-engine"), self.folder("handwriting-bench")
        self.work((engine, 900))
        self.work((bench, 90))
        self.assertEqual(self.parents(), {})
        self.work((engine, 900), (bench, 300))
        self.assertEqual(self.links()["handwriting-bench"],
                         {"parent": "handwriting-engine", "why": "name"})

    def test_everyday_words_connect_nothing(self):
        self.work((self.repository("shop-server"), 900), (self.repository("game-server"), 90))
        self.assertEqual(self.parents(), {})

    def test_initials_count_as_a_common_word(self):
        self.work((self.repository("private-compute-network"), 900), (self.folder("pcn-runs"), 90))
        self.assertEqual(self.parents(), {"pcn-runs": "private-compute-network"})

    def test_a_plain_folder_used_only_in_between_belongs_to_the_work_around_it(self):
        app, shots = self.repository("aurora"), self.folder("screenshots")
        self.work((app, 900), (shots, 60), (app, 900))
        self.assertEqual(self.links()["screenshots"], {"parent": "aurora", "why": "beside"})

    def test_a_repository_of_its_own_does_not_follow_from_the_neighbourhood(self):
        app, other = self.repository("aurora"), self.repository("model")
        self.work((app, 900), (other, 60), (app, 900))
        self.assertEqual(self.parents(), {})

    def test_a_folder_used_by_everyone_belongs_to_nobody(self):
        a, b, notes = self.repository("aurora"), self.repository("boreal"), self.folder("stuff")
        self.work((a, 900), (notes, 60), (a, 900))
        self.work((b, 900), (notes, 60), (b, 900))
        self.assertEqual(self.parents(), {})

    def test_chains_end_at_the_main_project(self):
        self.work((self.repository("engine"), 900))
        self.work((self.folder("engine-lab"), 200))
        self.work((self.folder("engine-lab-old"), 50))
        self.assertEqual(self.parents(), {"engine-lab": "engine", "engine-lab-old": "engine"})

    def test_unassigned_work_is_nobodys_child(self):
        self.work((self.repository("aurora"), 900), ("/opt/x", 30))
        self.assertEqual(self.parents(), {})


class TestRules(Family):
    def rule(self, folder, **kw):
        return dict({"prefix": folder, "project": folder.rsplit("/", 1)[1], "rank": "project"}, **kw)

    def test_a_rule_names_the_parent(self):
        lab = self.folder("lab")
        self.work((self.repository("aurora"), 900))
        self.work((lab, 90))
        self.assertEqual(self.links([self.rule(lab, parent="aurora")])["lab"],
                         {"parent": "aurora", "why": "rule"})

    def test_a_rule_keeps_a_project_apart(self):
        pack = self.folder("engine-packages")
        self.work((self.repository("engine"), 900))
        self.work((pack, 90))
        self.assertEqual(self.parents([self.rule(pack, parent="")]), {})

    def test_rules_in_a_circle_do_not_hang(self):
        a, b = self.folder("one"), self.folder("two")
        self.work((a, 90), (b, 90))
        links = self.parents([self.rule(a, parent="two"), self.rule(b, parent="one")])
        self.assertLessEqual(len(links), 1)


class TestStaying(Family):
    def test_a_link_stays_until_the_project_stands_on_its_own(self):
        engine, bench = self.repository("handwriting-engine"), self.folder("handwriting-bench")
        self.work((engine, 900), (bench, 300))
        before = self.links()
        self.work((bench, 500))            # together falls below a half
        self.assertEqual(self.parents(), {})
        self.assertEqual(self.parents(before=before), {"handwriting-bench": "handwriting-engine"})
        self.work((bench, 600))
        self.assertEqual(self.parents(before=before), {})

    def test_links_survive_the_file(self):
        families.save({"b": {"parent": "a", "why": "name"}})
        self.assertEqual(families.load(), {"b": {"parent": "a", "why": "name"}})
        families.default_path().write_text("broken", encoding="utf-8")
        self.assertEqual(families.load(), {})


class TestShowing(Family):
    PROJECTS = [dict({f: 0.0 for f in report.SUM_FIELDS}, name=n, api_usd=v, measured_usd=v,
                     share=v / 200) for n, v in (("engine", 100.0), ("other", 60.0),
                                                 ("engine-lab", 30.0), ("lone", 10.0))]
    LINKS = {"engine-lab": {"parent": "engine", "why": "folder"},
             "lone": {"parent": "gone", "why": "rule"}}

    def test_the_main_project_carries_the_sum(self):
        rows = families.arrange(self.PROJECTS, self.LINKS, report.SUM_FIELDS)
        self.assertEqual([(r["name"], r["api_usd"], [c["name"] for c in r["parts"]])
                          for r in rows],
                         [("engine", 130.0, ["engine-lab"]), ("other", 60.0, []),
                          ("gone", 10.0, ["lone"])])
        self.assertEqual(self.PROJECTS[0]["api_usd"], 100.0)

    def test_the_table_indents_the_parts_and_keeps_the_total(self):
        text = report.table({"projects": self.PROJECTS, "families": self.LINKS,
                             "api_usd_total": 200.0, "period": {}})
        lines = text.split("\n")
        at = next(i for i, line in enumerate(lines) if line.startswith("engine"))
        self.assertIn("$130.00", lines[at])
        self.assertTrue(lines[at + 1].startswith("  engine-lab"))
        self.assertIn("$200.00", next(line for line in lines if line.startswith("Total")))

    def test_small_parts_are_measured_against_their_family(self):
        names = [("big", 100000.0), ("engine", 1000.0), ("engine-lab", 90.0),
                 ("engine-a", 1.0), ("engine-b", 2.0)]
        projects = [dict(self.PROJECTS[0], name=n, api_usd=v) for n, v in names]
        links = {n: {"parent": "engine", "why": "folder"} for n, _ in names[2:]}
        text = report.table({"projects": projects, "families": links,
                             "api_usd_total": 101093.0, "period": {}})
        self.assertIn("  engine-lab", text)
        self.assertNotIn("engine-a", text)
        self.assertIn("  smaller parts", text)

    def test_the_list_says_why_and_how_to_change_it(self):
        text = report.families(self.PROJECTS, self.LINKS)
        self.assertIn("engine-lab", text)
        self.assertIn('"parent"', text)
        self.assertNotIn("\nother", text)

    def test_the_status_line_shows_the_main_project_with_its_sum(self):
        target = project_costs.summary_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"generated": "g", "projects": self.PROJECTS,
                                      "families": self.LINKS}), encoding="utf-8")
        entry = project_costs.running("engine-lab", "s", 5.0)
        self.assertEqual((entry["name"], entry["usd"]), ("engine", 135.0))
        entry = project_costs.running("engine", "s", 7.0)
        self.assertEqual((entry["name"], entry["usd"]), ("engine", 137.0))
        self.assertFalse(entry.get("new"))
        self.assertTrue(project_costs.running("brand-new", "s", 8.0)["new"])


class TestNewProject(Family):
    def test_a_project_the_summary_does_not_know_brings_the_next_run_forward(self):
        self.data.mkdir(parents=True, exist_ok=True)
        stamp = self.data / "collect.stamp"
        import os
        import time
        for took, minutes, due in ((1, 1, False), (1, 3, True), (60, 8, False), (60, 11, True)):
            stamp.write_text("0 {} 0".format(took), encoding="utf-8")
            then = time.time() - minutes * 60
            os.utime(stamp, (then, then))
            self.assertEqual(refresh.collect_due(soon=True), due, (took, minutes))
            self.assertFalse(refresh.collect_due() and minutes < 15)


class TestReportCommand(Family):
    def test_summary_file_and_table_know_the_families(self):
        import contextlib
        import io
        from ccsl import report_cli
        from tests.helpers import cost
        engine, lab = self.repository("engine"), self.repository("engine-lab")
        self.log("p", "a", [self.edit(engine), cost(9.0, 1, session="a")])
        self.log("p", "b", [self.edit(lab), cost(1.0, 2, session="b")])

        def run(*args):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                report_cli.main(list(args))
            return out.getvalue()
        table = run()
        self.assertIn("  engine-lab", table)
        self.assertIn("$10.00", table)
        summary = json.loads(project_costs.summary_path().read_text(encoding="utf-8"))
        self.assertEqual(summary["families"]["engine-lab"]["parent"], "engine")
        self.assertIn("engine-lab", run("--families"))
        # Asking for the main project brings its parts along.
        self.assertIn("  engine-lab", run("--project", "engine"))
        self.assertNotIn(attribution.UNASSIGNED, summary["families"])


if __name__ == "__main__":
    unittest.main()
