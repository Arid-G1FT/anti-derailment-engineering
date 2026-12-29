"""Issue #155: source-specific receipts across rule scope changes."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import codex_hook
import context_card
import session_state as sessions


RULE = "Never edit register.txt"


class DeliverySourceTests(unittest.TestCase):
    def check_receipt(self, history, source, expected, *, peer=False, before_report=False, role="user"):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory).resolve()
            root = home / "project"
            root.mkdir()
            store = home / "state"
            sid = str(uuid.uuid4())
            rollout = home / "sessions/2026/12/20" / f"rollout-2026-12-20T12-00-00-{sid}.jsonl"
            rollout.parent.mkdir(parents=True)
            rollout.touch()

            def hook(event, **fields):
                return codex_hook.handle(
                    dict(session_id=sid, cwd=str(root), hook_event_name=event, **fields), store)

            def append(row):
                with rollout.open("a", encoding="utf8") as stream:
                    stream.write(json.dumps(row) + "\n")

            def phase(name, origin):
                sessions.mutate(sid, root, lambda s: sessions.set_phase(
                    s, name, origin, confirmed=True), store)

            def preflight(call):
                decision = hook("PreToolUse", tool_name="Edit", tool_use_id=call,
                                tool_input={"file_path": "register.txt"})
                self.assertEqual(decision["hookSpecificOutput"]["permissionDecision"], "deny")
                state = sessions.load(sid, root, store)
                return state["behaviorCheck"]["calls"][call]["exposure"]

            with patch.dict(os.environ, CODEX_HOME=str(home)):
                hook("SessionStart", source="startup")
                hook("UserPromptSubmit", turn_id="goal", prompt="目标：核对通知")
                if history == "phase":
                    phase("draft", "user:phase-draft")
                    sessions.pin(sid, root, RULE, "user:old", store, phase="draft")
                    phase("review", "user:phase-review")
                    sessions.pin(sid, root, RULE, "user:new", store, phase="review")
                elif history == "version":
                    sessions.pin(sid, root, RULE, "user:old", store, rule_id="file", version=1)
                    sessions.pin(sid, root, RULE, "user:new", store, rule_id="file",
                                 version=2, replaces=1, confirmed=True)
                else:
                    sessions.pin(sid, root, RULE, "user:new", store)
                active = [row["source"] for row in context_card.entries(sessions.load(sid, root, store))
                          if row["text"] == RULE]
                self.assertEqual(active, ["user:new"])
                hook("PostModelRequest", kind="foreground_compaction", status="completed",
                     response_id="resp_scope", thread_id=sid, transcript_path=str(rollout))
                replacement = [] if peer else [
                    dict(type="message", role=role, content=[dict(type="input_text", text=RULE + ".")],
                         **source)]
                append(dict(type="compacted", payload=dict(compaction_response_id="resp_scope",
                            retained_context=dict(message_retention=dict(thread_id=sid)),
                            replacement_history=replacement)))
                hook("SessionStart", source="compact", transcript_path=str(rollout))
                if peer:
                    append(dict(type="response_item", metadata=dict(client_authored=False), payload=dict(
                        type="agent_message", author="/root/review", recipient="/root",
                        id="amsg_" + str(uuid.uuid4()), internal_chat_message_metadata_passthrough=dict(
                            content_item_metadata=[dict(provenance=dict(type="tool", namespace="collaboration"))]),
                        content=[dict(type="input_text", text=RULE)])))
                if before_report:
                    self.assertEqual(preflight("first"), "unknown")
                report = dict(sessionId=sid, epoch=1, objective="核对通知", files=[],
                              nextStep="inspect", verify=["git status"])
                out = subprocess.run(
                    [sys.executable, "-B", str(SCRIPTS / "guard.py"), "--root", str(root),
                     "--session", sid, "--epoch", "1", "--state-dir", str(store), "--json", "--save-report"],
                    input=json.dumps(report), capture_output=True, encoding="utf8", cwd=root, timeout=12)
                self.assertIn(out.returncode, (0, 2), out.stderr)
                state = sessions.load(sid, root, store)
                receipts = state["behaviorSources"]["receipts"]
                self.assertEqual(list(receipts.values()), [expected] if expected else [])
                if before_report:
                    self.assertEqual(preflight("first"), "unknown")
                self.assertEqual(preflight("after"),
                                 "available-but-conflicting-attempt" if expected else "unknown")
                self.assertFalse((root / "register.txt").exists())

    def test_exited_phase_requires_accurate_current_source(self):
        for source, expected in (({"turn_id": "old"}, None), ({}, None),
                                 ({"turn_id": "new"}, "context"), ({"id": "new"}, "context"),
                                 ({"id": "new", "turn_id": "old"}, None),
                                 ({"id": "old", "turn_id": "new"}, None),
                                 ({"turn_id": None}, None)):
            with self.subTest(source=source):
                self.check_receipt("phase", source, expected, before_report=bool(expected))

    def test_replaced_pin_requires_accurate_current_source(self):
        for source, expected in (({"turn_id": "old"}, None), ({}, None),
                                 ({"turn_id": "new"}, "context")):
            with self.subTest(source=source):
                self.check_receipt("version", source, expected)

    def test_null_message_id_leaves_the_turn_as_the_only_source(self):
        for role, source, expected in (
            ("user", {"id": None, "turn_id": "new"}, "context"),
            ("user", {"id": None, "turn_id": "old"}, None),
            ("user", {"id": None, "turn_id": None}, None),
            ("user", {"id": "", "turn_id": "new"}, None),
            ("user", {"id": "msg_other", "turn_id": "new"}, None),
            ("assistant", {"id": None, "turn_id": "new"}, None),
        ):
            with self.subTest(role=role, source=source):
                self.check_receipt("phase", source, expected, role=role, before_report=bool(expected))

    def test_plain_peer_delivery_does_not_resolve_a_historical_collision(self):
        self.check_receipt("phase", {}, None, peer=True)

    def test_unique_ordinary_rule_keeps_existing_receipts(self):
        self.check_receipt("ordinary", {}, "context")
        self.check_receipt("ordinary", {}, "delivery", peer=True, before_report=True)


if __name__ == "__main__":
    unittest.main()
