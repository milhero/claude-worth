import json
import subprocess
import unittest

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
            "in": 85, "out": 320, "cache_read": 780, "cache_write": 40}})
        self.assertEqual(entries["worth"]["models"]["claude-opus-5-5"]["out"], 100)
        self.assertEqual(entries["worth"]["to"], "2026-12-17")


class TestMerge(unittest.TestCase):
    def test_entries_of_the_same_source_are_replaced_and_others_kept(self):
        pc = {"project": "hw", "source": "PC (Windows)", "models": {}}
        old = {"project": "pcn", "source": "Mac", "models": {}}
        new = [{"project": "pcn", "source": "Mac", "models": {"m": {"out": 1}}}]
        self.assertEqual(other_machines.merged([pc, old], new, "Mac"), [pc] + new)
        self.assertEqual(other_machines.merged({"entries": [pc, old]}, new, "Mac"),
                         {"entries": [pc] + new})
        self.assertEqual(other_machines.merged(None, new, "Mac"), new)


class FakeSsh:
    def __init__(self, remote, read_code=0):
        self.remote, self.read_code, self.calls = remote, read_code, []

    def __call__(self, args, input=None, **kw):
        self.calls.append((args, input))
        if input is None:
            return subprocess.CompletedProcess(args, self.read_code, stdout=self.remote,
                                               stderr="")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")


class TestShare(unittest.TestCase):
    CFG = {"share_ssh": "me@server", "share_as": "Mac",
           "share_path": ".claude/claude-statusline/other-machines.json"}
    RECORDS = [record(DAY1, {"claude-opus-5-5": {"in": 1, "out": 2, "cache_read": 3,
                                                  "cache_write": 4}}, {"pcn": 1.0})]

    def test_the_server_file_gets_this_machines_entries_and_keeps_the_rest(self):
        pc = {"project": "hw", "source": "PC (Windows)", "models": {}}
        ssh = FakeSsh(json.dumps([pc]))
        self.assertTrue(other_machines.share(self.CFG, self.RECORDS, shares, run=ssh))
        (read_args, _), (write_args, written) = ssh.calls
        self.assertIn("BatchMode=yes", read_args)
        self.assertIn("me@server", write_args)
        content = json.loads(written)
        self.assertEqual(content[0], pc)
        self.assertEqual((content[1]["project"], content[1]["source"]), ("pcn", "Mac"))

    def test_an_unreachable_or_unreadable_server_is_never_overwritten(self):
        for ssh in (FakeSsh("", read_code=255), FakeSsh("{broken")):
            self.assertFalse(other_machines.share(self.CFG, self.RECORDS, shares, run=ssh))
            self.assertEqual(len(ssh.calls), 1)

    def test_nothing_happens_without_a_target(self):
        ssh = FakeSsh("[]")
        self.assertFalse(other_machines.share({"share_ssh": ""}, self.RECORDS, shares, run=ssh))
        self.assertEqual(ssh.calls, [])


if __name__ == "__main__":
    unittest.main()
