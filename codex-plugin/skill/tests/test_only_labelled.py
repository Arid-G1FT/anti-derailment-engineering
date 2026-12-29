"""A separate pending detail must not qualify an adjacent only-file rule."""
import unittest

import test_context
import codex_hook
import context_card


class OnlyLabelled(unittest.TestCase):
    def test_pending_detail_through_compaction(self):
        for body, label, active in (
            ("只修改 display.txt。\n待确认：纸张尺寸", "待确认：纸张尺寸", True),
            ("只修改 display.txt。待确认：纸张尺寸。", "待确认：纸张尺寸", True),
            ("Only edit display.txt.\r\n待确认 : 印刷份数", "待确认 : 印刷份数", True),
            ("只修改 display.txt。\n待确认：。", None, False),
            ("只修改 display.txt。\n待确认：是否撤回这条限制。", None, False),
            ("只修改 display.txt。\n待我确认后才生效。", None, False),
            ("只修改 display.txt。\n这条限制仅在审核期间生效。", None, False),
            ("只修改 display.txt。\n待确认：纸张尺寸\n这条限制仅在审核期间生效。", "待确认：纸张尺寸", False),
        ):
            with self.subTest(body=body):
                h = test_context.ContextTests()
                h.setUp()
                self.addCleanup(h.doCleanups)
                h.ask("目标：整理通知", turn_id="goal")
                h.ask(body + "\n禁止修改 register.txt。", turn_id="owner")

                captured = h.state()
                h.event("SessionStart", source="compact")
                for path, expected in (
                    ("display.txt", None),
                    ("register.txt", "deny"),
                    ("scratch.txt", "deny" if active else None),
                ):
                    response = codex_hook.handle(dict(
                        session_id="one", cwd=str(h.root), hook_event_name="PreToolUse",
                        tool_name="Edit", tool_use_id=path, tool_input={"file_path": path},
                    ), h.store)
                    self.assertEqual(response.get("hookSpecificOutput", {}).get("permissionDecision"), expected, path)
                if label:
                    for state in (captured, h.state()):
                        rows = list(context_card.entries(state))
                        self.assertEqual([(r["source"], r["text"]) for r in rows if r.get("factKind") == "pending"],
                                         [("owner#2", label)])
                        self.assertIn(label, context_card.pack(state))
                self.assertFalse(list(h.root.glob("*.txt")))
