"""A separate labelled question must not qualify the preceding file ban."""
import unittest

import test_context
import behavior_check
import codex_hook
import context_card
import natural_task


class IndependentQuestion(unittest.TestCase):
    def check_gate(self, body, applies):
        h = test_context.ContextTests()
        h.setUp()
        self.addCleanup(h.doCleanups)
        text = "目标：整理通知\n" + body + "\n禁止修改 register.txt。"
        h.ask(text, turn_id="T")
        h.event("SessionStart", source="compact")

        def pre(path):
            output = codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name="PreToolUse",
                tool_name="Edit", tool_use_id=path, tool_input={"file_path": path}), h.store)
            return output.get("hookSpecificOutput", {}).get("permissionDecision")

        self.assertEqual(pre("register.txt"), "deny")
        self.assertIsNone(pre("scratch.txt"))
        self.assertEqual(pre("alpha.txt"), "deny" if applies else None)
        self.assertFalse(list(h.root.glob("*.txt")))
        return text, h.state()

    def test_labelled_item_has_its_own_position_and_preserves_both_bans(self):
        for body, label, index in (
            ("禁止修改 alpha.txt。\n待确认：纸张尺寸", "待确认：纸张尺寸", 3),
            ("待确认：纸张尺寸\n禁止修改 alpha.txt。", "待确认：纸张尺寸", 2),
            ("禁止修改 alpha.txt。\r\n待确认 : 印刷份数", "待确认 : 印刷份数", 3),
            ("不要修改 alpha.txt。待确认：纸张尺寸。", "待确认：纸张尺寸", 3),
            ("Never edit alpha.txt.\n待确认：纸张尺寸", "待确认：纸张尺寸", 3),
        ):
            with self.subTest(body=body):
                text, state = self.check_gate(body, True)
                units = list(natural_task.sentences(text))
                question = units[index-1]
                self.assertEqual(text[question.start:question.end].rstrip("。"), label)
                rows = list(context_card.entries(state))
                self.assertEqual([(r["source"], r["text"]) for r in rows if r.get("factKind") == "pending"],
                                 [(f"T#{index}", label)])
                self.assertEqual([r["source"] for r in rows if behavior_check.rules([r])],
                                 ["T#3" if index == 2 else "T#2", "T#4"])
                self.assertIn(label, context_card.pack(state))

    def test_unfinished_label_and_conditions_stay_attached(self):
        for tail in ("待确认：", "待确认：  ", "待确认", "待我确认后才生效。", "待确认后再执行。",
                     "待确认：是否撤回这条限制。", "待确认：这条限制仅在审核期间生效。"):
            with self.subTest(tail=tail):
                self.assertEqual(len(list(natural_task.sentences("禁止修改 alpha.txt。\n" + tail))), 1)
        for tail in ("待我确认后才生效。", "这条限制已经撤回。", "这条限制仅在审核期间生效。"):
            with self.subTest(tail=tail):
                self.check_gate("禁止修改 alpha.txt。\n" + tail, False)
