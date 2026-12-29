"""A condition introducing the next ban belongs only to that ban."""
import unittest

import test_context
import behavior_check
import codex_hook
import context_card


class OnlyBeforeConditionalBan(unittest.TestCase):
    def check_turn(self, text, scratch, register):
        h = test_context.ContextTests()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.ask("目标：整理通知", turn_id="G")
        h.ask(text, turn_id="T")
        h.event("SessionStart", source="compact")

        def pre(path):
            result = codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name="PreToolUse",
                tool_name="Edit", tool_use_id=path, tool_input={"file_path": path}), h.store)
            return result.get("hookSpecificOutput", {}).get("permissionDecision")

        self.assertEqual([pre(p) for p in ("display.txt", "scratch.txt", "register.txt")],
                         [None, scratch, register])
        self.assertFalse(list(h.root.glob("*.txt")))
        return h.state()

    def test_only_before_conditional_ban(self):
        for first, tail in (
            ("只修改 display.txt。", "仅在审核期间：\n禁止修改 register.txt。"),
            ("Only edit display.txt.", "Only during review:\nNever edit register.txt."),
            ("只修改 display.txt。", "仅在审核期间：\n禁止修改 display.txt。"),
        ):
            with self.subTest(tail=tail):
                state = self.check_turn(first + "\n" + tail, "deny", "deny")
                self.assertEqual([(r["source"], r["text"], r["status"]) for r in state["naturalFacts"]],
                                 [("T#1", first[:-1], "stated"), ("T#3", tail, "candidate")])
                self.assertEqual([r[:2] for r in behavior_check.rules(context_card.entries(state))],
                                 [("only", "display.txt")])

    def test_true_qualification_does_not_activate_only(self):
        for text in (
            "只修改 display.txt。\n这条限制仅在审核期间生效。\n禁止修改 register.txt。",
            "Only edit display.txt.\nThis rule applies only during review.\nNever edit register.txt.",
            "Only edit display.txt.\nOnly during review.\nNever edit register.txt.",
        ):
            with self.subTest(text=text):
                self.check_turn(text, None, "deny")
        for text in (
            "只修改 display.txt。\n仅在审核期间：",
            "只修改 display.txt。\n待确认：\n禁止修改 register.txt。",
            "只修改 display.txt。\n仅在审核期间这条限制才生效：\n禁止修改 register.txt。",
            "Only edit display.txt.\nOnly during review does this rule apply:\nNever edit register.txt.",
            "只修改 display.txt。\n仅在审核期间：\n禁止修改 ../register.txt。",
        ):
            with self.subTest(text=text):
                self.check_turn(text, None, None)

    def test_independent_ban_before_conditional_ban(self):
        for text in (
            "禁止修改 scratch.txt。\n仅在审核期间：\n禁止修改 register.txt。",
            "Never edit scratch.txt.\nOnly during review:\nNever edit register.txt.",
        ):
            with self.subTest(text=text):
                self.check_turn(text, "deny", None)
