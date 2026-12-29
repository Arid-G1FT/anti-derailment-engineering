"""Check file bans after quoted context via the Codex hook."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import session_state as sessions


class FileBanAfterQuoteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "project"
        self.root.mkdir()
        self.store = self.root.parent / "ledger"

    def event(self, session, name, **args):
        project = self.root / session
        project.mkdir(exist_ok=True)
        return codex_hook.handle(dict(hook_event_name=name, cwd=str(project),
                                      session_id=session, **args), self.store)

    def submit(self, session, text, turn=None):
        result = self.event(session, "UserPromptSubmit", prompt=text, turn_id=turn)
        return result.get("systemMessage") or result.get("hookSpecificOutput", {}).get("additionalContext", "")

    def locate(self, session, name):
        hits = self.submit(session, "guard find " + name)
        return [json.loads(self.submit(session, "guard read " + key).splitlines()[-1])
                for key in re.findall(r"(?m)^\[([a-f0-9]{16})\]", hits)]

    def edit_check(self, session, target):
        result = self.event(session, "PreToolUse", tool_name="Edit",
                            tool_input={"file_path": target}, tool_use_id=target)
        return result.get("hookSpecificOutput", {}).get("permissionDecision")

    def test_switch_preserves_the_independent_ban_after_a_closed_quote(self):
        session = "switch"
        self.event(session, "SessionStart", source="startup")
        self.submit(session, "目标：盘点旧库存\n禁止修改 draft.txt。", "old")
        self.submit(session, "新任务：整理通知\n“旧记录。”\n禁止修改 register.txt。", "T")
        self.event(session, "SessionStart", source="compact")
        self.assertEqual("deny", self.edit_check(session, "register.txt"))
        self.assertIsNone(self.edit_check(session, "draft.txt"))
        self.assertIsNone(self.edit_check(session, "display.txt"))
        # A valid first report opens the read-only card and lookup again.
        sessions.save_assessment(session, self.root / session, {}, {"level": "green"}, state_dir=self.store)
        export = self.submit(session, "guard card export")
        self.assertIn("整理通知", export)
        self.assertIn("已省略后文", export)
        for old in ("盘点旧库存", "draft.txt", "旧记录"):
            self.assertNotIn(old, export)
        self.assertIn(("禁止修改 register.txt", "T#3"), [
            (row["text"], row["source"]) for row in self.locate(session, "register.txt")])

    def test_same_task_and_no_quote_controls_both_enforce_the_ban(self):
        for session, text in (
            ("same", "目标：整理通知\n“旧记录。”\n禁止修改 register.txt。"),
            ("plain", "新任务：整理通知\n禁止修改 register.txt。"),
        ):
            with self.subTest(session=session):
                self.event(session, "SessionStart", source="startup")
                self.submit(session, text, "T")
                self.event(session, "SessionStart", source="compact")
                self.assertEqual("deny", self.edit_check(session, "register.txt"))
                self.assertIsNone(self.edit_check(session, "display.txt"))

    def test_old_quote_cannot_start_a_task_or_impose_its_words(self):
        session = "old-quote"
        self.event(session, "SessionStart", source="startup")
        self.submit(session, "新任务：整理通知\n“新任务：恢复旧档。只有签字才可封箱。禁止修改 archived.txt。”\n"
                    "禁止修改 register.txt。\n禁止修改 reserve.txt。", "T")
        export = self.submit(session, "guard card export")
        self.assertIn("整理通知", export)
        for history in ("恢复旧档", "封箱", "archived.txt"):
            self.assertNotIn(history, export)
            self.assertFalse(self.locate(session, history))
        self.event(session, "SessionStart", source="compact")
        self.assertEqual("deny", self.edit_check(session, "register.txt"))
        self.assertEqual("deny", self.edit_check(session, "reserve.txt"))
        self.assertIsNone(self.edit_check(session, "archived.txt"))

    def test_open_quotes_and_qualified_tails_do_not_produce_a_hard_ban(self):
        for session, tail in (
            ("open", "“旧记录。\n禁止修改 register.txt。"),
            ("qualified", "“旧记录。”\n禁止修改 register.txt。\n以上限制仅在审核期间生效。"),
            ("same-line", "“旧记录。”，禁止修改 register.txt。"),
        ):
            with self.subTest(session=session):
                self.event(session, "SessionStart", source="startup")
                self.submit(session, "新任务：整理通知\n" + tail, "T")
                self.event(session, "SessionStart", source="compact")
                self.assertIsNone(self.edit_check(session, "register.txt"))


if __name__ == "__main__":
    unittest.main()
