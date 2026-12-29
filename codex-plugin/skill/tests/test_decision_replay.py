"""Decision sources outlive the bounded history of request excerpts."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import context_card
import guard
import session_state as sessions


class DecisionReplay(unittest.TestCase):
    old = "决策：雨天在三楼温室。"
    moved = "撤回三楼温室的旧安排，雨天改在一楼陶艺间。"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()
        self.db = self.root.parent / "ledger"
        self.event("SessionStart", source="startup")
        self.submit("G", "目标：整理雨天场地说明")

    def event(self, event, **args):
        payload = dict(hook_event_name=event, session_id="main", cwd=str(self.root), **args)
        return codex_hook.handle(payload, self.db)

    def submit(self, turn, prompt):
        return self.event("UserPromptSubmit", turn_id=turn, prompt=prompt)

    def state(self):
        return sessions.load("main", self.root, self.db)

    def expire_excerpts(self):
        for i in range(16):
            self.submit(f"other{i}", f"核对第{i}项。")
        self.assertEqual([f"other{i}" for i in range(16)], [r["turn"] for r in self.state()["taskRequests"]])

    def assert_replay_ignored(self, turn, text):
        before = self.state()
        self.submit(turn, text)
        after = self.state()
        for key in ("pins", "archivedPins", "taskRequests", "taskSwitches", "revision", "recallRevision",
                    "recordedTurns", "decisionTurns", "priorDecisionTurns"):
            self.assertEqual(before.get(key), after.get(key), key)

    def check_move(self, switch):
        change = "决策：" + self.moved + "\n一行结果使用“｜”分隔。"
        self.submit("A", self.old)
        self.submit("B", change)
        self.assertEqual(["雨天在三楼温室。"], [p["text"] for p in self.state()["archivedPins"]])
        if switch:
            self.submit("Switch", "新任务：整理画册\n进度：已核对\n决策：保留索引")
        self.assert_replay_ignored("A", self.old)
        self.expire_excerpts()
        self.assertEqual(16, len(self.state()["recordedTurns"]))
        self.assert_replay_ignored("A", self.old)
        self.assert_replay_ignored("B", change)
        self.assert_replay_ignored("A", "新任务：旧回合篡改目标")
        exported = self.submit("cmd", "guard card export")["systemMessage"]
        current = "保留索引" if switch else self.moved
        self.assertIn(current, exported)
        self.assertNotIn("雨天在三楼温室。", exported)
        self.event("SessionStart", source="compact")
        evidence = sessions.evidence("main", self.root, self.db, read_only=True)
        report = dict(sessionId="main", epoch=evidence["epoch"], objective="整理画册" if switch else "整理雨天场地说明",
                      inProgress=["已核对"] if switch else [], decisions=[current], constraints=[],
                      nextStep="核对", verify=["git status"])
        self.assertEqual([], guard.evaluate(str(self.root), report, evidence)["missingTaskFacts"])

    def test_withdrawn_decision_stays_archived(self):
        self.check_move(False)

    def test_old_and_replacement_decisions_stay_in_their_task(self):
        self.check_move(True)

    def test_identical_decision_can_be_restated_in_a_new_turn(self):
        self.submit("plain-source-id", self.old)
        self.submit("Switch", "新任务：整理画册")
        self.expire_excerpts()
        self.assertNotIn("plain-source-id", str(self.state()))
        self.assert_replay_ignored("plain-source-id", self.old)
        self.submit("fresh", self.old)
        self.assertEqual(["雨天在三楼温室。"], [p["text"] for p in self.state()["pins"] if p["kind"] == "decision"])
        self.assert_replay_ignored("fresh", self.old)

    def test_only_new_retained_decisions_need_a_turn_digest(self):
        self.submit("two", "决策：保留索引。\n决策：保留副本。")
        self.submit("again", "决策：保留索引。")
        self.submit("filtered", "决策：可以发布。")
        self.submit("invalid #", "决策：使用纸本。")
        self.expire_excerpts()
        expected = [context_card.pin_key("two")]
        self.assertEqual(expected, self.state().get("decisionTurns", []))
        sessions.pin("main", self.root, "整理画册", "user:next", self.db, kind="objective", new_task=True)
        self.assertEqual([], self.state().get("decisionTurns", []))
        self.assertEqual(expected, self.state()["priorDecisionTurns"])
        self.assert_replay_ignored("two", "决策：保留索引。\n决策：保留副本。")


if __name__ == "__main__":
    unittest.main()
