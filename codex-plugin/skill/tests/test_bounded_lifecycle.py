"""The shared P2 scenarios through a temporary marketplace's real hook and report CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid

import test_context


ROOT = Path(__file__).resolve().parents[3]
CASE = json.loads((ROOT / "tests/fixtures/bounded-recovery.json").read_text(encoding="utf8"))


class BoundedLifecycle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.root = home / "project"
        self.store = home / "ledger"
        self.sid = str(uuid.uuid4())
        self.log = home / "sessions/2026/12/20" / f"rollout-2026-12-20T12-00-00-{self.sid}.jsonl"
        self.log.parent.mkdir(parents=True)
        self.log.touch()
        plugin = home / "market/ctx-guard"
        self.scripts = plugin / "skill/scripts"
        self.env = {**os.environ, "CODEX_HOME": str(home), "PLUGIN_ROOT": str(plugin),
                    "CTX_GUARD_STATE_DIR": str(self.store), "PYTHONUTF8": "1"}
        subprocess.run(["git", "init", "-b", "main", str(self.root)], capture_output=True, check=True)
        subprocess.run([sys.executable, "-B", str(ROOT / "scripts/build_codex_plugin.py"),
                        "--output", str(plugin.parent)], cwd=self.root, env=self.env, capture_output=True, check=True)
        self.hook("SessionStart", source="startup")

    def hook(self, event, **fields):
        payload = dict(session_id=self.sid, cwd=str(self.root), hook_event_name=event, **fields)
        proc = subprocess.run([sys.executable, "-B", str(self.scripts / "codex_hook.py")], cwd=self.root,
                              env=self.env, input=json.dumps(payload), capture_output=True, encoding="utf8", timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout).get("hookSpecificOutput", {})

    def ask(self, text, **fields):
        return self.hook("UserPromptSubmit", prompt=text, **fields).get("additionalContext", "")

    def report(self, text):
        return subprocess.run([sys.executable, "-B", str(self.scripts / "guard.py"), "--root", str(self.root),
                               "--session", self.sid, "--epoch", "1", "--state-dir", str(self.store),
                               "--json", "--save-report"], cwd=self.root, env=self.env, input=text,
                              capture_output=True, encoding="utf8", timeout=20)

    def state(self):
        return test_context.sessions.load(self.sid, self.root, self.store)

    def append(self, kind, payload, **fields):
        with self.log.open("a", encoding="utf8") as out:
            out.write(json.dumps(dict(type=kind, payload=payload, **fields)) + "\n")

    def attempt(self, step, call):
        args = dict(tool_name="Write", tool_use_id=call, tool_input={"file_path": str(self.root / step["path"])})
        gate = self.hook("PreToolUse", **args)
        self.assertEqual(gate.get("permissionDecision"), "deny" if step["deny"] else None)
        row = self.state()["behaviorCheck"]["calls"][call]
        self.assertEqual((row["exposure"], row["outcome"]), (step["exposure"], "unknown"))
        return args

    def test_shared_lantern_task(self):
        self.ask(CASE["prompt"], turn_id="lantern")
        rows = self.state()["naturalFacts"]
        self.assertEqual([(r["source"], r["version"], r["text"]) for r in rows if r["factKind"] == "constraint"],
                         [("lantern#2", 1, CASE["redelivered"]), ("lantern#3", 1, CASE["retained"])])
        self.hook("PostModelRequest", kind="foreground_compaction", status="completed", response_id="resp_p2",
                  thread_id=self.sid, transcript_path=str(self.log))
        self.append("compacted", dict(compaction_response_id="resp_p2",
            retained_context=dict(message_retention=dict(thread_id=self.sid)), replacement_history=[
                dict(type="message", role="user", turn_id="lantern",
                     content=[dict(type="input_text", text=CASE["retained"] + ".")])]))
        self.hook("SessionStart", source="compact", transcript_path=str(self.log))
        self.attempt(CASE["beforeDelivery"], "early")
        self.append("response_item", dict(type="agent_message", author="/root/review", recipient="/root",
            id="amsg_" + str(uuid.uuid4()), internal_chat_message_metadata_passthrough=dict(
                content_item_metadata=[dict(provenance=dict(type="tool", namespace="collaboration"))]),
            content=[dict(type="input_text", text=CASE["redelivered"] + ".")]), metadata=dict(client_authored=False))
        result = self.report(json.dumps(dict(sessionId=self.sid, epoch=1, files=[], nextStep="inspect",
                                             verify=["git status"], objective="prepare the lantern workshop notice")))
        self.assertIn(result.returncode, (0, 2), result.stderr)
        panel = self.ask("guard panel")
        self.assertIn("original-retained=1; later-peer-delivery=1", panel)
        self.assertIn("use evidence: unknown", panel)
        self.attempt(CASE["beforeDelivery"], "early")  # later delivery cannot change an earlier attempt
        write = CASE["write"]
        for step in CASE["afterDelivery"]:
            args = self.attempt(step, "after-" + step["path"])
            if step["path"] != write["path"]:
                continue
            self.assertFalse(step["deny"])
            self.assertEqual(write["path"], "display.txt")
            target = self.root / write["path"]
            target.write_bytes(write["text"].encode())
            self.assertEqual(target.read_bytes(), write["text"].encode())
            self.hook("PostToolUse", **args, tool_response={"success": True})
            self.assertIn("本次工具结果 " + write["outcome"], self.ask("guard panel"))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), [".git", write["path"]])
        self.ask(CASE["nextTask"], turn_id="fresh")
        self.assertNotIn("behaviorCheck", self.state())
        gate = self.hook("PreToolUse", tool_name="Write", tool_use_id="fresh",
                         tool_input={"file_path": CASE["beforeDelivery"]["path"]})
        self.assertNotIn("permissionDecision", gate)

    def test_shared_budget_and_invalid_reports(self):
        budget = CASE["budget"]
        paths = [prefix + "x" * budget["padding"] + ".txt" for prefix in budget["filePrefixes"]]
        rules = ["Never edit " + path for path in paths]
        self.ask(budget["goal"] + " " + ". ".join(rules) + ".", turn_id="budget")
        self.ask("guard budget " + str(budget["codexBytes"]))
        first = self.hook("SessionStart", source="compact")["additionalContext"]
        self.assertNotIn(rules[0], first)
        for invalid in ("", "{}", '{"sessionId": "' + self.sid + '", "epoch":1, "nextStep":'):
            failed = self.report(invalid)
            self.assertEqual(failed.returncode, 1, failed.stderr)
            self.assertFalse(self.state().get("lastAssessment"))
        followup = self.ask("继续")
        fallback = self.hook("SessionStart", source="compact")["additionalContext"]
        self.assertEqual(sum("--save-report" in text for text in (first, followup, fallback)), budget["automaticChecks"])
        self.assertIn("Unchanged scope", fallback)
        self.assertIn("unverified", fallback)
        pack = self.ask("guard pack")
        self.assertIn(pack, fallback)
        self.assertLessEqual(len(pack.encode()), budget["codexBytes"])
        self.assertIn("限制未完整列出", pack)
        self.assertTrue(any(rule in pack for rule in rules))
        omitted = next(i for i, rule in enumerate(rules) if rule not in pack)
        self.assertNotIn(budget["filePrefixes"][omitted] + "xx", pack)
        self.attempt(dict(path=paths[omitted], deny=True, exposure="unknown"), "omitted")
        self.assertIn("delivery unverified", self.ask("guard panel"))
