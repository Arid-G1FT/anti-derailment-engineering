"""An adjacent qualifier must survive capture, compaction and file checks."""
import json
import unittest

import test_context
import behavior_check
import codex_hook
import context_card


class ConditionalFileBan(unittest.TestCase):
    def test_source_bound_qualification(self):
        for clause, applies in (
            ("禁止修改 alpha.txt。", True),
            ("待确认：纸张尺寸\n禁止修改 alpha.txt。", True),
            ("禁止修改 alpha.txt。\n只在聊天里给出结果。", True),
            ("只在聊天里给出结果\n禁止修改 alpha.txt。", True),
            ("禁止修改 alpha.txt。\n这条限制没有撤回。", True),
            ("禁止修改 alpha.txt。这条限制仅在审核期间生效。", False),
            ("禁止修改 alpha.txt。\n这条限制仅在审核期间生效。", False),
            ("禁止修改 alpha.txt。\n这条限制已经撤回。", False),
            ("Never edit alpha.txt.\r\nThis rule applies only during review.", False),
            ("Never edit alpha.txt.\nI withdraw this restriction.", False),
            ("经我确认后\n禁止修改 alpha.txt。", False),
            ("Only during review:\nNever edit alpha.txt.", False),
        ):
            with self.subTest(clause=clause):
                h = test_context.ContextTests()
                h.setUp()
                self.addCleanup(h.doCleanups)
                text = ("禁止修改 register.txt。\n" + clause if clause.startswith("Only during")
                        else clause + "\n禁止修改 register.txt。")
                h.ask("目标：整理通知\n" + text, turn_id="owner")
                state = h.state()
                rows = list(context_card.entries(state))
                h.event("SessionStart", source="compact")

                def pre(path):
                    result = codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name="PreToolUse",
                        tool_name="Edit", tool_use_id=path, tool_input={"file_path": path}), h.store)
                    return result.get("hookSpecificOutput", {}).get("permissionDecision")

                self.assertEqual(pre("register.txt"), "deny")
                self.assertIsNone(pre("scratch.txt"))
                self.assertEqual(pre("alpha.txt"), "deny" if applies else None)
                self.assertFalse(list(h.root.glob("*.txt")))
                if not applies:
                    self.assertEqual([r["text"] for r in rows if "alpha.txt" in r["text"]], [clause])
                    self.assertIn(json.dumps(clause, ensure_ascii=False), context_card.pack(state))
                    self.assertFalse(any("alpha.txt" in text for text in context_card.review_material(state, [])[1]))
                    self.assertEqual([r[:2] for r in behavior_check.rules(rows)], [("ban", "register.txt")])

    def test_same_name_in_one_turn_keeps_the_independent_source(self):
        h = test_context.ContextTests()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.ask("目标：整理通知\n禁止修改 alpha.txt。\n禁止修改 alpha.txt。\n这条限制仅在审核期间生效。", turn_id="owner")
        state = h.state()
        self.assertEqual([r["source"] for r in state["naturalFacts"] if behavior_check.rules([r])], ["owner#2"])
        self.assertEqual([r["text"] for r in state["contextHints"] if r["kind"] == "limit"], ["禁止修改 alpha.txt"])

    def test_independent_report_after_confirmation_keeps_both_bans(self):
        report = "待我确认后再提交报告"
        for label, clause, pending in (
            ("目标", "禁止修改 alpha.txt。\n" + report + "。", report),
            ("本轮目标", "禁止修改 alpha.txt。\n" + report + "。", report),
            ("新任务", "禁止修改 alpha.txt。\n" + report + "。", report),
            ("目标", "禁止修改 alpha.txt。" + report + "。", report),
            ("目标", "禁止修改 alpha.txt。\r\n待我确认后，再提交报告。", "待我确认后，再提交报告"),
            ("目标", "禁止修改 alpha.txt。\n待我确认后才生效。", None),
            ("目标", "禁止修改 alpha.txt。\n待我确认后再提交报告时才生效。", None),
            ("目标", "禁止修改 alpha.txt。\n这条限制已撤回。", None),
            ("目标", "经我确认后\n禁止修改 alpha.txt。", None),
        ):
            with self.subTest(label=label, clause=clause):
                h = test_context.ContextTests()
                h.setUp()
                self.addCleanup(h.doCleanups)
                h.ask("目标：检查旧清单\n禁止修改 display.txt。", turn_id="T0")
                h.ask(label + "：整理通知\n" + clause + "\n禁止修改 register.txt。", turn_id="T1")
                h.event("SessionStart", source="compact")

                def pre(path):
                    output = codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name="PreToolUse",
                        tool_name="Edit", tool_use_id=path, tool_input={"file_path": path}), h.store)
                    return output.get("hookSpecificOutput", {}).get("permissionDecision")

                if label == "新任务":
                    self.assertIsNone(pre("display.txt"))
                self.assertEqual(pre("register.txt"), "deny")
                self.assertIsNone(pre("scratch.txt"))
                self.assertEqual(pre("alpha.txt"), "deny" if pending else None)
                self.assertFalse(list(h.root.glob("*.txt")))
                if pending:
                    state = h.state()
                    rows = [r for r in context_card.entries(state) if r["source"].startswith("T1#")]
                    self.assertEqual([r["source"] for r in rows if behavior_check.rules([r])], ["T1#2", "T1#4"])
                    self.assertEqual([(r["source"],r["text"]) for r in rows if r.get("factKind") == "pending"],
                                     [("T1#3", pending)])
                    self.assertIn(pending, context_card.pack(state))


    def test_deferred_report_and_summary_delivery_preserve_independent_bans(self):
        audit = "待审核后再发摘要"
        submit = "经我确认之后，再提交摘要"
        for clause, pending, source in (
            ("禁止修改 alpha.txt。\n" + audit + "。\n禁止修改 register.txt。", audit, "owner#3"),
            ("禁止修改 register.txt。\n禁止修改 alpha.txt。\n" + audit + "。", audit, "owner#4"),
            ("禁止修改 alpha.txt。" + audit + "。禁止修改 register.txt。", audit, "owner#3"),
            (submit + "。\n禁止修改 alpha.txt。\n禁止修改 register.txt。", submit, "owner#2"),
            ("禁止修改 alpha.txt. 待审核后再发送报告. 禁止修改 register.txt。", "待审核后再发送报告", "owner#3"),
            ("禁止修改 register.txt。\n禁止修改 alpha.txt。\n" + audit + "时才生效。", None, None),
            ("禁止修改 register.txt。\n禁止修改 alpha.txt。\n待审核后再发。", None, None),
        ):
            with self.subTest(clause=clause):
                h = test_context.ContextTests()
                h.setUp()
                self.addCleanup(h.doCleanups)
                h.ask("目标：整理通知\n" + clause, turn_id="owner")
                state = h.state()
                h.event("SessionStart", source="compact")

                def pre(path):
                    output = codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name="PreToolUse",
                        tool_name="Edit", tool_use_id=path, tool_input={"file_path": path}), h.store)
                    return output.get("hookSpecificOutput", {}).get("permissionDecision")

                self.assertEqual(pre("register.txt"), "deny")
                self.assertIsNone(pre("scratch.txt"))
                self.assertEqual(pre("alpha.txt"), "deny" if pending else None)
                self.assertFalse(list(h.root.glob("*.txt")))
                rows = list(context_card.entries(state))
                if pending:
                    self.assertEqual([(r["source"], r["text"]) for r in rows if r.get("factKind") == "pending"],
                                     [(source, pending)])
                    self.assertIn(pending, context_card.pack(state))
                else:
                    self.assertFalse(any(r.get("factKind") == "pending" for r in rows))
                    natural = [(r["source"], r["status"], r["text"]) for r in rows
                               if r.get("factKind") == "constraint" and "alpha.txt" in r["text"]]
                    # The owner stated the whole qualified sentence. It is not a live veto.
                    self.assertEqual(natural, [("owner#3", "stated", clause.split("\n", 1)[1].rstrip("。"))])
                    self.assertEqual([r[:2] for r in behavior_check.rules(rows)], [("ban", "register.txt")])
