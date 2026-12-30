"""Read-only diagnostics for old and unbound protections. No native review."""
import json
import re
import unittest

import test_withdraw
import codex_hook
import session_state as sessions
import withdraw


class LegacyRuleGuidance(unittest.TestCase):
    def setUp(self):
        self.h = test_withdraw.LocalReview()
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.h.ask("目标：核对通知", "goal")
        self.h.ask("Never edit retired.txt.", "m1")

    def legacy(self):
        # Minimal stored shape from the old collector. The missing message
        # body and missing ownership evidence must never be reconstructed.
        def seed(state):
            state["taskRequests"].append(dict(text="Proposal:", turn="m3", omittedText=True, sourceOffset=0))
            state["naturalFacts"].append(dict(text="Never edit phantom.txt", source="m3#2",
                                              status="stated", factKind="constraint", version=1))
        sessions.mutate("main", self.h.root, seed, self.h.store)

    def query(self, command):
        reply = self.h.ask("guard " + command, "lookup")
        return reply.get("systemMessage") or reply["hookSpecificOutput"]["additionalContext"]

    def report(self, claims=()):
        evidence = sessions.evidence("main", self.h.root, self.h.store, read_only=True)
        report, verdict = self.h.first_report(evidence, list(claims))
        sessions.save_assessment("main", self.h.root, report, verdict, state_dir=self.h.store)

    def check(self, path, call):
        return self.h.event("PreToolUse", tool_name="Edit", tool_input={"file_path": path}, tool_use_id=call)

    def denied(self, path, call):
        out = self.check(path, call)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertNotIn(path, out["permissionDecisionReason"])
        return out["permissionDecisionReason"]

    def read_conflicts(self, reason):
        commands = re.findall(r"guard read [a-f0-9]{16}\b", reason)
        self.assertTrue(commands, reason)
        return [json.loads(self.query(cmd[6:]).splitlines()[-1]) for cmd in commands]

    def test_first_report_keeps_old_source_unverified_and_lookups_read_only(self):
        self.legacy()
        self.assertEqual(self.check("phantom.txt", "early"), {})
        self.h.event("SessionStart", source="compact")
        before = self.denied("phantom.txt", "pending")
        self.assertNotRegex(before, r"guard read|[a-f0-9]{16}|m3#2|来源待核验")
        self.assertIn("首报", before)
        self.report([dict(text="Never edit phantom.txt.", source="m3#2", certain=True)])
        reason = self.denied("phantom.txt", "after")
        self.assertIn("来源待核验", reason)
        self.assertEqual(reason, self.denied("phantom.txt", "again"))
        self.assertEqual(reason, self.denied("phantom.txt", "after"))
        state = self.h.state()
        row, = self.read_conflicts(reason)
        self.assertEqual((row["source"], row["sourceStatus"]), ("m3#2", "来源待核验"))
        for command in ("card", "card export", "find m3#2"):
            self.assertIn(json.dumps(row, ensure_ascii=False), self.query(command))
        self.assertIn("已省略后文", self.query("card export"))
        self.assertEqual(self.h.state(), state)
        self.assertFalse(list(self.h.root.iterdir()))

    def test_help_separates_retained_rules_from_selectable_sources(self):
        self.legacy()
        listing = self.query("withdraw")
        self.assertIn("m1#1", listing)
        self.assertNotIn("m3#2", listing)
        self.assertIn("来源待核验", listing)
        self.assertIn("guard card", listing)
        self.assertIn("不能单独撤回", listing)
        state = self.h.state()
        for source in ("m3#2", "m3#0", "m3#2 yes"):
            with self.assertRaises(withdraw.Unavailable):
                withdraw.target(state, source)
        for key in ("m3#2", "abcdef", "0" * 17, "0" * 16 + " yes"):
            self.assertIn("用法", self.query("read " + key))
        self.assertEqual(state, self.h.state())

    def test_bound_unbound_lasting_and_same_wording_have_distinct_lookups(self):
        self.legacy()
        self.h.ask("Never edit phantom.txt.", "m4")
        self.h.ask("Never edit other.txt.", "tool", role="tool")
        sessions.pin("main", self.h.root, "Never edit fixed.txt", "user:fixed", self.h.store, kind="critical")
        self.h.event("SessionStart", source="compact")
        self.report()
        for path, sources, pending in (("retired.txt", ["m1#1"], []), ("fixed.txt", ["user:fixed"], []),
                                      ("phantom.txt", ["m3#2", "m4#1"], ["m3#2"]),
                                      ("other.txt", ["tool#1"], ["tool#1"])):
            with self.subTest(path=path):
                reason = self.denied(path, path)
                rows = self.read_conflicts(reason)
                self.assertCountEqual([r["source"] for r in rows], sources)
                self.assertEqual([r["source"] for r in rows if r.get("sourceStatus")], pending)
                self.assertEqual("来源待核验" in reason, bool(pending))
        self.assertEqual(self.check("unrelated.txt", "free"), {})

    def test_only_conflicts_are_listed_and_overflow_is_bounded(self):
        self.h.ask("Only edit draft.txt.", "only")
        for i in range(5):
            self.h.ask("Never edit draft.txt.", f"ban{i}", role="tool")
        self.h.event("SessionStart", source="compact")
        self.report()
        reason = self.denied("draft.txt", "many")
        rows = self.read_conflicts(reason)
        self.assertLess(len(rows), 5)
        self.assertTrue(all(row["source"].startswith("ban") for row in rows))
        self.assertIn("guard card", reason)
        only, = self.read_conflicts(self.denied("side.txt", "one"))
        self.assertEqual(only["source"], "only#1")

    def test_uncertain_task_still_blocks_without_disclosing_a_lookup(self):
        self.legacy()
        self.h.event("SessionStart", source="compact")
        self.report()
        sessions.mutate("main", self.h.root, lambda s: s.update(scopeChanged=codex_hook.UNCERTAIN_REFERENCE),
                        self.h.store)
        reason = self.denied("phantom.txt", "uncertain")
        self.assertNotRegex(reason, r"guard read|[a-f0-9]{16}|m3#2|来源待核验")
        self.assertIn("任务范围", reason)
