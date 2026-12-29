import json
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ccsl import attribution, other_machines

DAY1 = 1797508800000   # 2026-12-17, noon UTC
DAY2 = DAY1 + 2 * 86400000


def record(start, models, project_shares):
    return {"start_ms": start, "models": models, "_shares": project_shares}


def shares(rec):
    return rec["_shares"]


class TestExport(unittest.TestCase):
    def test_tokens_follow_the_project_shares_and_dates_span_the_sessions(self):
        records = [
            record(DAY1, {"claude-opus-5-5": {"in": 100, "out": 400, "cache_read": 1000,
                                               "cache_write": 0, "usd": 3.0},
                          "<synthetic>": {"in": 0, "out": 0, "cache_read": 0, "cache_write": 0}},
                   {"pcn": 0.75, "worth": 0.25}),
            record(DAY2, {"claude-opus-5-5": {"in": 10, "out": 20, "cache_read": 30,
                                               "cache_write": 40}},
                   {"pcn": 1.0}),
            record(DAY2, {"claude-opus-5-5": {"in": 5, "out": 5, "cache_read": 5,
                                               "cache_write": 5}},
                   {attribution.UNASSIGNED: 1.0}),
        ]
        entries = {e["project"]: e for e in other_machines.export(records, "Mac", shares)}
        self.assertEqual(sorted(entries), ["pcn", "worth"])
        pcn = entries["pcn"]
        self.assertEqual(pcn["source"], "Mac")
        self.assertEqual((pcn["from"], pcn["to"]), ("2026-12-17", "2026-12-19"))
        self.assertEqual(pcn["models"], {"claude-opus-5-5": {
            "in": 85, "out": 320, "cache_read": 780, "cache_write": 40,
            "cache_write_1h": 40}})
        self.assertEqual(entries["worth"]["models"]["claude-opus-5-5"]["out"], 100)
        self.assertEqual(entries["worth"]["to"], "2026-12-17")


class FakeSsh:
    """Runs the remote command here, in a folder that stands for the home there."""

    def __init__(self, home, code=None):
        self.home, self.code, self.calls = home, code, []

    def __call__(self, args, **kw):
        self.calls.append((args, kw))
        if self.code is not None:
            return subprocess.CompletedProcess(args, self.code)
        # Split like the shell over there does. The shell here may be cmd.exe,
        # which knows no single quotes.
        command = [sys.executable] + shlex.split(args[-1])[1:]
        return subprocess.run(command, cwd=str(self.home),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class TestShare(unittest.TestCase):
    CFG = {"share_ssh": "me@server", "share_as": "Mac",
           "share_path": ".claude/claude-statusline/other-machines.json"}
    RECORDS = [record(DAY1, {"claude-opus-5-5": {"in": 1, "out": 2, "cache_read": 3,
                                                  "cache_write": 4}}, {"pcn": 1.0})]

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(self.home), True)
        self.file = self.home / self.CFG["share_path"]
        self.file.parent.mkdir(parents=True)

    def test_the_server_file_gets_this_machines_entries_and_keeps_the_rest(self):
        pc = {"project": "hw", "source": "PC (Windows)", "models": {}}
        old = {"project": "gone", "source": "Mac", "models": {}}
        self.file.write_text(json.dumps([pc, old]), encoding="utf-8")
        ssh = FakeSsh(self.home)
        self.assertTrue(other_machines.share(self.CFG, self.RECORDS, shares, run=ssh))
        args, kw = ssh.calls[0]
        self.assertIn("BatchMode=yes", args)
        self.assertIn("me@server", args)
        self.assertNotIn('"', args[-1])
        # Windows ssh hangs on piped output and loses the end of piped input.
        self.assertEqual({kw.get(k) for k in ("stdin", "stdout", "stderr")}, {subprocess.DEVNULL})
        content = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual(content[0], pc)
        self.assertEqual([(e["project"], e["source"]) for e in content[1:]], [("pcn", "Mac")])

    def test_a_missing_file_is_created(self):
        self.file.parent.rmdir()
        self.assertTrue(other_machines.share(self.CFG, self.RECORDS, shares, run=FakeSsh(self.home)))
        self.assertEqual(json.loads(self.file.read_text(encoding="utf-8"))[0]["project"], "pcn")

    def test_an_unreachable_server_or_unreadable_file_is_never_overwritten(self):
        self.assertFalse(other_machines.share(self.CFG, self.RECORDS, shares,
                                              run=FakeSsh(self.home, code=255)))
        self.file.write_text("{broken", encoding="utf-8")
        self.assertFalse(other_machines.share(self.CFG, self.RECORDS, shares,
                                              run=FakeSsh(self.home)))
        self.assertEqual(self.file.read_text(encoding="utf-8"), "{broken")

    def test_nothing_happens_without_a_target(self):
        ssh = FakeSsh(self.home)
        self.assertFalse(other_machines.share({"share_ssh": ""}, self.RECORDS, shares, run=ssh))
        self.assertEqual(ssh.calls, [])


if __name__ == "__main__":
    unittest.main()
