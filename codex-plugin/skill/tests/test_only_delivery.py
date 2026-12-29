"""The user can constrain the delivery channel independently of a file rule."""
import unittest

import test_context
import codex_hook
import context_card


class OnlyDeliveryTests(unittest.TestCase):
    def check_gate(self, continuation, applies, *, split=True):
        harness = test_context.ContextTests()
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        goal = "目标：整理通知"
        limits = ("只修改 display.txt。", continuation, "禁止修改 register.txt。")
        if split:
            harness.ask(goal, turn_id="goal")
            harness.ask("\n".join(limits), turn_id="owner")
        else:
            harness.ask(goal + "。" + "".join(limits), turn_id="owner")
        harness.event("SessionStart", source="compact")

        def pre(path):
            output = codex_hook.handle(
                dict(session_id="one", cwd=str(harness.root), hook_event_name="PreToolUse",
                     tool_name="Edit", tool_use_id=path, tool_input={"file_path": path}),
                harness.store,
            )
            return output.get("hookSpecificOutput", {}).get("permissionDecision")

        index = 1 if split else 2
        display = next(row for row in context_card.entries(harness.state())
                       if row.get("source") == f"owner#{index}" and row.get("factKind") == "constraint")
        self.assertEqual(pre("display.txt"), None)
        self.assertEqual(pre("register.txt"), "deny")
        self.assertEqual(pre("scratch.txt"), "deny" if applies else None)
        self.assertEqual(display["status"], "stated" if applies else "candidate")
        if applies:
            self.assertEqual(display["text"], "只修改 display.txt")
        else:
            self.assertIn(continuation, display["text"])
        self.assertFalse(list(harness.root.glob("*.txt")))

    def test_independent_chat_delivery_preserves_the_file_rule(self):
        for split in (True, False):
            with self.subTest(split=split):
                self.check_gate("只在聊天里给出结果。", True, split=split)

    def test_condition_on_prior_rule_is_preserved(self):
        self.check_gate("这条限制仅在审核期间生效。", False)

    def test_delivery_condition_on_editing_is_preserved(self):
        self.check_gate("只在聊天里给出结果后才允许修改 display.txt。", False)

    def test_explicit_file_reference_after_chat_delivery_is_preserved(self):
        self.check_gate("只在聊天里给出结果。\n前述文件限制仅在审核期间生效。", False)
