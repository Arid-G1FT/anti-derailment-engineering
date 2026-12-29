"""Codex notice for the existing size boundary on automatic collection."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import session_state as sessions


NOTICE = "这条消息达到 512 字符，文件限制未自动采集。请将完整限制及其适用条件另作简短消息发送，再用 guard card 核对。仍按现有授权执行。"
REQUEST = "请写换班通知。\n禁止修改 queue.txt。\n"


def sized(text, size, tail=""):
    return text + "补" * (size - len(text) - len(tail)) + tail


class PromptLengthNoticeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)

    def fixture(self, name):
        self.root = self.base / name
        self.root.mkdir()
        self.store = self.root.parent / f"{name}-state"

    def event(self, name, **args):
        return codex_hook.handle(dict(hook_event_name=name, cwd=str(self.root),
                                      session_id="main", **args), self.store)

    def submit(self, text, turn="source", **meta):
        return self.event("UserPromptSubmit", prompt=text, turn_id=turn, **meta)

    def start(self):
        self.event("SessionStart", source="startup")

    def edit(self, path):
        result = self.event("PreToolUse", tool_name="Edit", tool_input={"file_path": path},
                            tool_use_id=path)
        self.assertFalse((self.root / path).exists())
        return result.get("hookSpecificOutput", {}).get("permissionDecision")

    def state(self):
        return sessions.load("main", self.root, self.store)

    def test_character_boundary_and_existing_precheck(self):
        for size in (511, 512):
            with self.subTest(size=size):
                self.fixture(str(size))
                self.start()
                old = "目标：整理值班表\n禁止修改 existing.txt。"
                self.assertEqual({}, self.submit(old, "prior"))
                text = sized(REQUEST, size)
                self.assertEqual(size, len(text))
                self.assertGreater(len(text.encode("utf-8")), 512)
                expected = {"systemMessage": NOTICE} if size == 512 else {}
                self.assertEqual(expected, self.submit("  " + text + "\n"))
                card = self.submit("guard card export", "card")["systemMessage"]
                for value in ("换班通知", "queue.txt"):
                    self.assertEqual(size == 511, value in card)
                self.assertNotIn("补补", card)
                self.assertIsNone(self.edit("queue.txt"))
                self.assertIn("context compacted", self.event("SessionStart", source="compact")[
                    "hookSpecificOutput"]["additionalContext"])
                self.assertEqual("deny" if size == 511 else None, self.edit("queue.txt"))
                self.assertEqual("deny", self.edit("existing.txt"))
                self.assertIsNone(self.edit("free.txt"))

    def test_no_truncation_replay_or_leak(self):
        self.fixture("replay")
        self.start()
        self.submit("任务目标：核对值班表", "prior")
        first = sized(REQUEST, 512, "\n如果负责人确认，则仅按名单执行。")
        next_prompt = sized(REQUEST, 640, "\n等待负责人确认后再决定。")
        self.assertEqual({}, self.submit(first, "prior"))
        self.assertEqual({"systemMessage": NOTICE}, self.submit(first, "length-1"))
        self.assertEqual({}, self.submit(first, "length-1"))
        self.assertEqual({"systemMessage": NOTICE}, self.submit(next_prompt, "length-2"))
        self.assertEqual({}, self.submit(first, "length-1"))
        state = self.state()
        self.assertEqual(["prior"], [row["turn"] for row in state["taskRequests"]])
        persisted = json.dumps(state, ensure_ascii=False)
        for value in ("queue.txt", "负责人确认", "补补", "length-1", "length-2"):
            self.assertNotIn(value, persisted)
        self.event("SessionStart", source="compact")
        self.assertIsNone(self.edit("queue.txt"))

    def test_pending_first_report_and_explicit_switch_are_preserved(self):
        self.fixture("pending")
        self.start()
        recall = self.event("SessionStart", source="compact")["hookSpecificOutput"]["additionalContext"]
        reply = self.submit(sized(REQUEST, 512), "during-report")
        self.assertEqual(NOTICE, reply.get("systemMessage"))
        self.assertEqual({"hookEventName": "UserPromptSubmit", "additionalContext": recall},
                         reply["hookSpecificOutput"])
        self.assertEqual("context compacted", self.state()["pending"])
        self.assertIsNone(self.edit("queue.txt"))

        self.fixture("switch")
        self.start()
        self.submit("目标：整理旧任务\n禁止修改 existing.txt。", "prior")
        switch = sized("新任务：整理换班通知\n禁止修改 queue.txt。\n", 512)
        self.assertEqual({"systemMessage": NOTICE}, self.submit(switch, "new-task"))
        self.assertEqual({}, self.submit(switch, "new-task"))
        self.assertEqual([], self.state()["taskRequests"])
        self.assertEqual(1, len(self.state()["archivedAudits"]))
        self.event("SessionStart", source="compact")
        self.assertIsNone(self.edit("existing.txt"))
        self.assertIsNone(self.edit("queue.txt"))

    def test_only_direct_primary_user_input_with_current_hook_evidence_notifies(self):
        self.fixture("control")
        text = sized(REQUEST, 512)
        self.assertEqual({}, self.submit(text))
        self.assertFalse(self.store.exists())
        self.start()
        for i, (body, meta) in enumerate((
            (text, {"role": "assistant"}),
            (text, {"source": "tool"}),
            (text, {"agent_id": "worker"}),
            (text, {"parent_thread_id": "different"}),
            (text, {"role": None}),
            (text, {"thread_id": "different"}),
            (text, {"turn": None}),
            ("<file>" + text + "</file>", {}),
            ("请整理通知。\n<attachment>" + text + "</attachment>", {}),
            ("# Files mentioned\n\n## My request:\n" + text, {}),
            ("“" + text + "”", {}),
            ("For reference: " + text, {}),
            (sized("请整理通知。\n", 513, "\n```\n内容\n```"), {}),
        )):
            with self.subTest(meta=meta, intro=body[:30]):
                self.assertEqual({}, self.submit(body, **({"turn": f"control-{i}"} | meta)))
        self.assertEqual({}, self.submit("请整理通知。密码是 DEMO_MARKER。", "private"))
        self.assertNotIn("DEMO_MARKER", json.dumps(self.state(), ensure_ascii=False))
        for cmd in (sized("guard find abc ", 512), "guard check", "guard card export"):
            self.assertNotEqual(NOTICE, self.submit(cmd).get("systemMessage"))
        self.assertEqual(["请整理通知"], [fact["text"] for fact in self.state()["naturalFacts"]])

    def test_verified_first_long_turn_notifies_without_starting_a_ledger(self):
        self.fixture("first")
        prompt = sized(REQUEST, 512)
        owner = {"thread_id": "main", "role": "user"}
        self.assertEqual({"systemMessage": NOTICE}, self.submit(prompt, **owner))
        self.assertEqual({"systemMessage": NOTICE}, self.submit(prompt, **owner))
        self.assertFalse(self.store.exists())
        self.start()
        state = self.state()
        self.assertEqual("startup", state["source"])
        self.assertTrue(state["fileReviewMain"])
        self.assertEqual([], state["taskRequests"])
        self.assertFalse(state.get("naturalFacts"))
        self.assertEqual({"systemMessage": NOTICE}, self.submit(prompt, **owner))
        self.assertEqual({}, self.submit(prompt, **owner))

    def test_missing_ledger_requires_explicit_owner_and_thread_evidence(self):
        self.fixture("unverified-first")
        text = sized(REQUEST, 512)
        for meta in (
            {}, {"thread_id": "main"}, {"role": "user"},
            {"thread_id": "different", "role": "user"},
            {"thread_id": "main", "role": "assistant"},
            {"thread_id": "main", "role": "user", "actor": "tool"},
            {"thread_id": "main", "role": "user", "agent_id": "worker"},
            {"thread_id": "main", "role": "user", "turn": None},
            {"thread_id": "main", "role": "user", "turn": "invalid turn"},
        ):
            with self.subTest(meta=meta):
                self.assertEqual({}, self.submit(text, **meta))
        owner = {"thread_id": "main", "role": "user"}
        for body in (
            "<file>" + text + "</file>",
            "# Files mentioned\n\n## My request:\n" + text,
            "For reference: " + text,
            "“" + text + "”",
            sized("guard budget ", 512),
            sized("guard share ", 512),
            sized("guard find ", 512),
        ):
            with self.subTest(intro=body[:30]):
                self.assertNotEqual(NOTICE, self.submit(body, **owner).get("systemMessage"))
        self.assertFalse(self.store.exists())

    def test_new_complete_short_messages_have_independent_sources(self):
        self.fixture("resubmit")
        self.start()
        self.submit(sized(REQUEST, 512))
        self.submit("请写换班通知。", "resend-goal")
        self.submit("禁止修改 queue.txt。", "resend-rule")
        card = self.submit("guard card export", "card")["systemMessage"]
        for value in ("resend-goal#1", "resend-rule#1", "换班通知", "queue.txt"):
            self.assertIn(value, card)
        self.event("SessionStart", source="compact")
        self.assertEqual("deny", self.edit("queue.txt"))
        self.assertIsNone(self.edit("free.txt"))
