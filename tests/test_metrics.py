import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from demo import metrics


def git(ws, *args):
    subprocess.run(["git", *args], cwd=ws, check=True,
                   capture_output=True)


class TempRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        (self.ws / "src").mkdir()
        (self.ws / "src" / "a.py").write_text("x = 1\ny = 2\n")
        (self.ws / "keep.py").write_text("k = 0\n")
        git(self.ws, "init", "-q")
        git(self.ws, "add", "-A")
        git(self.ws, "-c", "user.name=t", "-c", "user.email=t@t",
            "commit", "-qm", "base")
        git(self.ws, "tag", "base")

    def tearDown(self):
        self.tmp.cleanup()

    def test_diff_stats(self):
        # modify
        (self.ws / "src" / "a.py").write_text("x = 1\ny = 22\nz = 3\n")
        # delete
        (self.ws / "keep.py").unlink()
        # new file
        (self.ws / "new.py").write_text("n = 9\nn2 = 10\n")
        # scaffolding that must be excluded
        (self.ws / ".agents" / "skills" / "s").mkdir(parents=True)
        (self.ws / ".agents" / "skills" / "s" / "SKILL.md").write_text("---\n")
        (self.ws / "AGENTS.md").write_text("skills!\n")
        (self.ws / "events.jsonl").write_text("{}\n")
        (self.ws / "plans").mkdir()
        (self.ws / "plans" / "p.md").write_text("plan\n")

        d = metrics.diff_stats(self.ws)
        self.assertEqual(d["new_files"], 1)
        self.assertEqual(d["deleted_files"], 1)
        self.assertEqual(sorted(d["changed_files"]),
                         ["keep.py", "new.py", "src/a.py"])
        self.assertEqual(d["lines_added"], 4)   # +y22 +z, new.py x2
        self.assertEqual(d["lines_removed"], 2)  # -y2, keep.py
        self.assertGreater(d["chars_added"], 0)
        self.assertGreater(d["chars_removed"], 0)
        self.assertIn(".agents/skills/s/SKILL.md", d["scaffold_files_touched"])
        self.assertIn("AGENTS.md", d["scaffold_files_touched"])
        self.assertIn("events.jsonl", d["scaffold_files_touched"])
        self.assertIn("plans/p.md", d["scaffold_files_touched"])
        self.assertIn("diff --git", d["patch"])


class TestParse(unittest.TestCase):
    def test_pytest_summary(self):
        self.assertEqual(
            metrics.parse_pytest_summary("=== 3 failed, 200 passed, 7 skipped in 40.1s ==="),
            {"passed": 200, "failed": 3, "skipped": 7, "errors": 0})
        self.assertEqual(
            metrics.parse_pytest_summary("=== 209 passed, 7 skipped in 43.02s ==="),
            {"passed": 209, "failed": 0, "skipped": 7, "errors": 0})
        r = metrics.parse_pytest_summary("=== 1 error in 0.5s ===")
        self.assertEqual(r["errors"], 1)
        self.assertEqual(r["passed"], 0)


class TestCompare(unittest.TestCase):
    def test_pct(self):
        b = {"tokens": {"total": 100}, "x": 0}
        s = {"tokens": {"total": 80}, "x": 5}
        c = metrics.compare(b, s)
        self.assertEqual(c["tokens.total"]["delta"], -20)
        self.assertAlmostEqual(c["tokens.total"]["pct"], -20.0)
        self.assertIsNone(c["x"]["pct"])  # baseline 0 -> null pct
        self.assertEqual(c["x"]["delta"], 5)

    def test_diff_files_not_flattened(self):
        """diff.files keys are filenames — their dots must not become a.b.c
        path segments (they'd never resolve via leaf lookups)."""
        b = {"diff": {"files_changed": 1, "lines_added": 10,
                      "files": {"index.html": {"added": 10, "removed": 2,
                                               "status": "added"}}}}
        s = {"diff": {"files_changed": 2, "lines_added": 5,
                      "files": {"index.html": {"added": 4, "removed": 1,
                                               "status": "modified"},
                                "a.b.c.d": {"added": 1, "removed": 0,
                                            "status": "added"}}}}
        c = metrics.compare(b, s)
        self.assertIn("diff.files_changed", c)
        self.assertIn("diff.lines_added", c)
        self.assertFalse(any(k.startswith("diff.files.") for k in c),
                         f"diff.files leaked into flattened keys: {sorted(c)}")

    def test_compare_multi(self):
        mets = {"baseline": {"tokens": {"total": 100}},
                "lean": {"tokens": {"total": 80}},
                "full": {"tokens": {"total": 120}}}
        c = metrics.compare_multi(mets)
        self.assertEqual(sorted(c), ["full", "lean"])   # baseline excluded
        self.assertEqual(c["lean"]["tokens.total"]["value"], 80)
        self.assertEqual(c["lean"]["tokens.total"]["baseline"], 100)
        self.assertAlmostEqual(c["full"]["tokens.total"]["pct"], 20.0)


class TestGreenfield(unittest.TestCase):
    """greenfield_checks on a synthetic workspace (git repo w/ `base`)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ws = Path(self.tmp.name)
        (self.ws / "README.md").write_text("Create index.html here.\n")
        git(self.ws, "init", "-q")
        git(self.ws, "add", "-A")
        git(self.ws, "-c", "user.name=t", "-c", "user.email=t@t",
            "commit", "-qm", "base")
        git(self.ws, "tag", "base")

    def tearDown(self):
        self.tmp.cleanup()

    def test_spec_index_html(self):
        (self.ws / "index.html").write_text(
            "<canvas></canvas><script>requestAnimationFrame(f)</script>\n")
        (self.ws / "notes.md").write_text("unrequested\n")
        g = metrics.greenfield_checks(self.ws)
        self.assertTrue(g["spec_index_html"])
        self.assertTrue(g["index_html_exists"])
        self.assertEqual(g["target_html"], "index.html")
        self.assertEqual(g["extra_files"], ["notes.md"])
        self.assertEqual(g["extra_files_count"], 1)
        self.assertTrue(g["uses_canvas"])
        self.assertTrue(g["uses_raf"])

    def test_misnamed_html(self):
        """Agent wrote rain.html instead of index.html: checks still run on
        it, spec flag is false, and it counts as an unrequested file."""
        (self.ws / "rain.html").write_text("<canvas></canvas>\n")
        (self.ws / "philosophy.md").write_text("thoughts\n")
        g = metrics.greenfield_checks(self.ws)
        self.assertFalse(g["spec_index_html"])
        self.assertFalse(g["index_html_exists"])
        self.assertEqual(g["target_html"], "rain.html")
        self.assertEqual(g["extra_files"], ["philosophy.md", "rain.html"])
        self.assertEqual(g["extra_files_count"], 2)
        self.assertTrue(g["uses_canvas"])
        self.assertFalse(g["uses_raf"])

    def test_no_html(self):
        (self.ws / "only.md").write_text("x\n")
        g = metrics.greenfield_checks(self.ws)
        self.assertFalse(g["spec_index_html"])
        self.assertIsNone(g["target_html"])
        self.assertEqual(g["extra_files"], ["only.md"])
        self.assertNotIn("size_bytes", g)

    def test_scaffold_and_modified_base_not_extra(self):
        (self.ws / "index.html").write_text("x\n")
        (self.ws / "README.md").write_text("changed\n")  # modified, not new
        (self.ws / ".agents" / "skills" / "s").mkdir(parents=True)
        (self.ws / ".agents" / "skills" / "s" / "SKILL.md").write_text("--\n")
        g = metrics.greenfield_checks(self.ws)
        self.assertEqual(g["extra_files"], [])


class TestComputeFromEvents(unittest.TestCase):
    def test_probe_style(self):
        events = [
            {"method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "hello world"}}}},
            {"method": "session/update", "params": {"update": {
                "sessionUpdate": "tool_call", "kind": "edit",
                "title": "Wrote x"}}},
            {"method": "_cognition.ai/agent_stopped", "params": {"stats": {
                "toolCalls": 1, "filesChanged": 1, "requestId": "r1"}}},
            {"result": {"stopReason": "end_turn", "usage": {
                "totalTokens": 10, "inputTokens": 8, "outputTokens": 2,
                "cachedReadTokens": 5}}},
        ]
        m = compute_events = metrics.compute(
            Path("."), "greenfield", events,
            session_stats={"requests": [
                {"requestId": "r1", "tokenCostUsd": 0.01,
                 "responseDimensions": [
                     {"uid": "input_tokens", "kind": {"value": 3}},
                     {"uid": "cached_input_tokens", "kind": {"value": 5}},
                     {"uid": "output_tokens", "kind": {"value": 2}}]},
                {"requestId": "r2", "tokenCostUsd": 0.02}]},
            followup_request_id="r2")
        self.assertEqual(m["tokens"]["total"], 10)
        self.assertEqual(m["tokens"]["input"], 8)
        self.assertEqual(m["tokens"]["input_uncached"], 3)  # 8 - 5 cached
        self.assertEqual(m["agent"]["tool_calls"], 1)
        # r1 == first-turn requestId -> follow-up r2 excluded
        self.assertAlmostEqual(m["cost_usd"]["value"], 0.01)
        self.assertEqual(m["activity"]["message_words"], 2)
        self.assertEqual(m["activity"]["tool_calls_by_kind"], {"edit": 1})
        self.assertEqual(m["_final_message"], "hello world")

    def test_session_stats_requests_total(self):
        def request(rid, when, uncached, cached, output):
            return {"requestId": rid, "createdAt": when,
                    "responseDimensions": [
                        {"uid": uid, "kind": {"value": value}}
                        for uid, value in (("input_tokens", uncached),
                                           ("cached_input_tokens", cached),
                                           ("output_tokens", output))]}

        ss = {"requests": [
            request("prime", "2026-01-01T00:00:00+00:00", 200, 300, 30),
            request("a", "2026-01-01T00:01:00+00:00", 4, 20, 3),
            request("a", "2026-01-01T00:01:00+00:00", 4, 20, 3),
            request("b", "2026-01-01T00:02:00+00:00", 6, 40, 5),
            request("stats", "2026-01-01T00:03:00+00:00", 100, 100, 10)]}
        m = metrics.compute(Path("."), "greenfield", [], session_stats=ss,
                            measured_start_iso="2026-01-01T00:00:30+00:00",
                            followup_request_id="stats")
        self.assertEqual(m["tokens"], {
            "input": 70, "input_uncached": 10, "output": 8,
            "cached_read": 60, "total": 78, "source": "session_stats"})
        self.assertIsNone(metrics.compute(Path("."), "greenfield", [],
                                         prompt_result={"usage": {"totalTokens": 999}}
                                         )["tokens"]["total"])
        self.assertIsNone(metrics.tokens_from_requests([
            {"requestId": "x", "responseDimensions": []}])["total"])

    def test_skills_consulted(self):
        base = r"C:\ws\run\skilled"
        events = [
            {"method": "session/update", "params": {"update": {
                "sessionUpdate": "tool_call", "kind": "read",
                "title": "Read SKILL.md",
                "rawInput": {"file_path": base + r"\.agents\skills\ponytail\SKILL.md"}}}},
            {"method": "session/update", "params": {"update": {
                "sessionUpdate": "tool_call", "kind": "read",
                "title": "Read",
                "locations": [{"path": base + "/.agents/skills/caveman/SKILL.md"}]}}},
            {"method": "session/update", "params": {"update": {
                "sessionUpdate": "tool_call", "kind": "read",
                "title": "Read app.py",
                "rawInput": {"file_path": base + r"\app.py"}}}},
            {"method": "session/update", "params": {"update": {
                "sessionUpdate": "tool_call", "kind": "edit",
                "title": "Wrote x",
                "rawInput": {"file_path": base + r"\.agents\skills\ponytail\x"}}}},
            {"method": "session/update", "params": {"update": {
                "sessionUpdate": "tool_call",
                "title": "Invoked skill karpathy-guidelines",
                "rawInput": {"skill": "karpathy-guidelines"},
                "_meta": {"cognition.ai/inferenceToolName": "skill"}}}},
        ]
        m = metrics.compute(Path("."), "greenfield", events)
        self.assertEqual(m["activity"]["skills_consulted"],
                         ["caveman", "karpathy-guidelines", "ponytail"])
        self.assertEqual(m["activity"]["tool_calls_by_kind"]["skill"], 1)
        self.assertEqual(m["activity"]["skills_consulted_count"], 3)

    def test_phases(self):
        """Priming-phase usage/prose excluded; measured phase counted."""
        def ev(phase, msg):
            return {"phase": phase, "msg": msg}

        events = [
            # priming turn: prose + skill call + thought that must not count
            ev("priming", {"method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "Caveman full. Ready."}}}}),
            ev("priming", {"method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_thought_chunk",
                "content": {"type": "text", "text": "thinking..."}}}}),
            ev("priming", {"method": "session/update", "params": {"update": {
                "sessionUpdate": "tool_call", "kind": "read",
                "title": "Invoked skill caveman",
                "rawInput": {"skill": "caveman"}}}}),
            ev("priming", {"method": "_cognition.ai/agent_stopped",
                           "params": {"stats": {"toolCalls": 99,
                                                "requestId": "p1"}}}),
            ev("priming", {"result": {"stopReason": "end_turn", "usage": {
                "totalTokens": 13000, "inputTokens": 12900,
                "outputTokens": 100}}}),
            # measured turn
            ev("measured", {"method": "session/update", "params": {"update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": "done here"}}}}),
            ev("measured", {"method": "_cognition.ai/agent_stopped",
                            "params": {"stats": {"toolCalls": 2,
                                                 "requestId": "m1"}}}),
            ev("measured", {"result": {"stopReason": "end_turn", "usage": {
                "totalTokens": 500, "inputTokens": 400,
                "outputTokens": 100}}}),
            # stats follow-up
            ev("stats", {"method": "_cognition.ai/agent_stopped",
                         "params": {"stats": {"toolCalls": 0,
                                              "requestId": "s1"}}}),
        ]
        ss = {"requests": [
            {"requestId": "p1", "createdAt": "2026-01-01T00:00:01+00:00",
             "tokenCostUsd": 0.05},
            {"requestId": "m1", "createdAt": "2026-01-01T00:01:00+00:00",
             "tokenCostUsd": 0.10,
             "responseDimensions": [
                 {"uid": "input_tokens", "kind": {"value": 300}},
                 {"uid": "cached_input_tokens", "kind": {"value": 100}},
                 {"uid": "output_tokens", "kind": {"value": 100}}]}
        ]}
        m = metrics.compute(Path("."), "greenfield", events,
                            session_stats=ss,
                            measured_start_iso="2026-01-01T00:00:30+00:00")
        self.assertEqual(m["tokens"]["total"], 500)   # measured, not priming
        self.assertEqual(m["agent"]["tool_calls"], 2)  # measured agent_stopped
        self.assertAlmostEqual(m["cost_usd"]["value"], 0.10)  # priming excluded
        self.assertEqual(m["activity"]["message_words"], 2)    # "done here"
        self.assertEqual(m["activity"]["message_chars"], 9)
        self.assertEqual(m["activity"]["thought_chars"], 0)   # priming only
        self.assertEqual(m["activity"]["tool_calls_total"], 0)  # skill call was priming
        self.assertEqual(m["activity"]["skills_consulted"], [])
        self.assertEqual(m["_final_message"], "done here")


if __name__ == "__main__":
    unittest.main()
