"""Replay protection for retained milestones and repeated decision sources."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import context_card
import session_state as sessions


class FactReplay(unittest.TestCase):
    goal = "目标：整理雨天场地说明"
    progress = "进度：已核对旧温室"
    decision = "决策：雨天在三楼温室。"
    move = "决策：撤回三楼温室的旧安排，雨天改在一楼陶艺间。\n一行结果使用“｜”分隔。"
    switch = "新任务：清点画册\n进度：已核对展架\n决策：保留索引"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()
        self.db = self.root.parent / "ledger"
        self.event("SessionStart", source="startup")

    def event(self, event, **args):
        payload = dict(hook_event_name=event, session_id="main", cwd=str(self.root), **args)
        return codex_hook.handle(payload, self.db)

    def submit(self, turn, text, **extra):
        return self.event("UserPromptSubmit", turn_id=turn, prompt=text, **extra)

    def state(self):
        return sessions.load("main", self.root, self.db)

    def assert_replay_ignored(self, turn, text):
        before = self.state()
        self.submit(turn, text)
        after = self.state()
        for state in (before, after):
            for key in ("promptSeq", "events", "hookObservations"):
                state.pop(key, None)
        self.assertEqual(before, after)

    def check_replay(self, turn, text, *, switch=True):
        for ref, original in (("G", self.goal), ("P", self.progress), ("A", self.decision),
                              ("A2", self.decision), ("B", self.move)):
            self.submit(ref, original)
        if switch:
            self.submit("switch", self.switch)
        for i in range(16):
            self.submit(f"x{i}", f"检查第{i}项。")
        before = self.state()
        self.assertEqual([f"x{i}" for i in range(16)], [r["turn"] for r in before["taskRequests"]])
        self.assertEqual(16, len(before["recordedTurns"]))
        self.assert_replay_ignored(turn, text)
        self.assert_replay_ignored(turn, "新任务：重放时目标已被改写")
        self.assertNotIn(text[3:], self.submit("export", "guard card export")["systemMessage"])
        self.submit("fresh", text)
        self.assertIn(text[3:], [p["text"] for p in self.state()["pins"]])
        self.assert_replay_ignored("fresh", text)

    def test_repeated_decision_after_move(self):
        self.check_replay("A2", self.decision, switch=False)

    def test_repeated_decision_after_switch(self):
        self.check_replay("A2", self.decision)

    def test_old_progress_cannot_replace_current_progress(self):
        self.check_replay("P", self.progress)

    def test_old_objective_cannot_replace_current_objective(self):
        self.check_replay("G", self.goal)

    def test_repeated_source_can_expire_before_the_move(self):
        self.submit("A", self.decision)
        for i in range(2, 20):
            self.submit(f"A{i}", self.decision)
        self.assertNotIn("A2", [row["turn"] for row in self.state()["taskRequests"]])
        self.submit("B", self.move)
        self.assert_replay_ignored("A2", self.decision)
        self.assertEqual([context_card.pin_key(t) for t in ("A", "B")], self.state()["decisionTurns"])

    def test_only_accepted_facts_without_an_existing_decision_receipt_count(self):
        self.submit("both", self.goal + "\n" + self.progress)
        self.submit("regular", "核对第九项。")
        self.submit("untrusted #", self.progress)
        self.submit("tool", self.progress, role="tool")
        self.submit("sensitive", "目标：修改密码")
        self.submit("candidate", "决策：周一发货。\n但须主管签字。")
        self.submit("primary", self.decision)
        self.submit("alias", self.decision)
        self.assertEqual([context_card.pin_key(t) for t in ("both", "alias")], self.state().get("factSourceTurns"))
        self.assertEqual([context_card.pin_key("primary")], self.state()["decisionTurns"])

    def test_bounded_private_receipts_survive_the_manual_task_switch(self):
        for i in range(65):
            self.submit(f"old-source-{i}", self.progress)
        sessions.pin("main", self.root, "清点画册", "user:next", self.db, kind="objective", new_task=True)
        state = self.state()
        retained = [context_card.pin_key(f"old-source-{i}") for i in range(1, 65)]
        self.assertEqual(retained, state.get("factSourceTurns"))
        self.assertNotIn("old-source-", str(state))
        self.assert_replay_ignored("old-source-1", self.progress)
        for query in ("guard card", "guard card export", "guard pack"):
            answer = str(self.submit("query", query))
            self.assertIn("清点画册", answer)
            self.assertNotIn("factSourceTurns", answer)
            self.assertFalse(any(digest in answer for digest in retained))

    def test_missing_receipts_are_not_reconstructed_from_legacy_wording(self):
        sessions.pin("main", self.root, self.progress[3:], "UserPromptSubmit", self.db, kind="progress")
        self.assertNotIn("factSourceTurns", self.state())
        self.submit("new", self.progress)
        self.assertEqual([context_card.pin_key("new")], self.state().get("factSourceTurns"))


if __name__ == "__main__":
    unittest.main()
