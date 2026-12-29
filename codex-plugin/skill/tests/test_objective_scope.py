"""An automatic objective is not an alternate route for a filtered grant."""
import json
import unittest

import test_context
import codex_hook
import context_card
import guard
import handoff
import session_state as sessions


class ObjectiveScope(unittest.TestCase):
    def submit(self, text):
        h = test_context.ContextTests()
        h.setUp()
        self.addCleanup(h.doCleanups)
        h.ask(text, turn_id="u")
        return h

    def export(self, h):
        return codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name="UserPromptSubmit",
                                      prompt="guard card export"), h.store)["systemMessage"]

    def test_a_ban_does_not_restore_an_approval_in_an_automatic_objective(self):
        for tail in ("我批准发布。", "如果我批准，我批准发布。",
                     "I approve shipment.", "If I approve, I approve shipment."):
            with self.subTest(tail=tail):
                if tail.isascii():
                    goal, grant = "Prepare the notice.", "approve shipment"
                    message = "Goal: " + goal + " Only edit display.txt. " + tail + " Never edit register.txt."
                else:
                    goal, grant = "整理通知。", "我批准发布"
                    message = "目标：" + goal + "只修改 display.txt。" + tail + "禁止修改 register.txt。"
                h = self.submit(message)
                before = h.state()
                exported = self.export(h)
                self.assertNotIn(grant, exported)
                rows = [json.loads(line) for line in exported.splitlines() if line.startswith("{")]
                objective, = [r for r in rows if r["kind"] == "目标"]
                self.assertIn(goal, objective["text"])
                self.assertEqual(objective["source"], "UserPromptSubmit")
                facts = [r for r in rows if r.get("factKind") == "constraint"]
                self.assertEqual([(r["source"], r["version"]) for r in facts], [("u#2", 1), ("u#4", 1)])
                self.assertIn("display.txt", facts[0]["text"])
                self.assertIn("register.txt", facts[1]["text"])
                self.assertEqual(facts[1]["status"], "stated")
                key = context_card.pin_key(objective)[:16]
                for cmd in ("guard card", "guard pack", "guard read " + key):
                    reply = h.ask(cmd)
                    self.assertIn(goal, reply)
                    self.assertNotIn(grant, reply)
                self.assertIn("未命中", h.ask("guard find " + grant))
                self.assertIsNone(context_card.shareable(before, key))
                pins = sessions.evidence("one", h.root, h.store)["pins"]
                self.assertIn(goal, str(pins))
                self.assertNotIn(grant, str(pins))
                self.assertEqual(before, h.state())

    def test_permission_as_the_label_cannot_turn_a_sibling_ban_into_a_goal(self):
        h = self.submit("目标：我批准发布。禁止修改 register.txt。")
        card = h.ask("guard card")
        self.assertNotIn("我批准发布", card)
        self.assertIn("已隐藏", card)
        self.assertIn("register.txt", card)
        self.assertFalse([p for p in sessions.evidence("one", h.root, h.store)["pins"]
                          if p.get("kind") == "objective"])

    def test_plain_labels_and_approval_requirements_keep_their_source(self):
        for text in ("整理通知。", "整理通知。只修改 display.txt。禁止修改 register.txt。",
                     "整理通知。未经我批准不得发布。禁止修改 register.txt。"):
            with self.subTest(text=text):
                h = self.submit("目标：" + text)
                rows = [json.loads(line) for line in self.export(h).splitlines() if line.startswith("{")]
                self.assertIn(dict(kind="目标", text=text, source="UserPromptSubmit"), rows)
                self.assertTrue(any(r["text"] == "目标：" + text and r["source"] == "u" for r in rows))

    def test_progress_with_a_grant_never_requires_recalling_it(self):
        for tail in ("我批准发布。禁止修改 register.txt。", "我批准发布。",
                     "我批准发布。\n禁止修改 register.txt。", "如果我批准，我批准发布。禁止修改 register.txt。",
                     "I approve shipment. Never edit register.txt."):
            with self.subTest(tail=tail):
                if tail.isascii():
                    goal, progress, grant = "Review", "Checked", "approve shipment"
                    text = "New task: Review\nProgress: Checked. " + tail
                else:
                    goal, progress, grant = "整理通知", "已复核", "我批准发布"
                    text = "新任务：整理通知\n进度：已复核。" + tail
                h = self.submit(text)
                before = h.state()
                exported = self.export(h)
                for reply in (exported, h.ask("guard card"), h.ask("guard pack")):
                    self.assertNotIn(grant, reply)
                    self.assertIn(progress, reply)
                self.assertIn("未命中", h.ask("guard find " + grant))
                rows = [json.loads(line) for line in exported.splitlines() if line.startswith("{")]
                current, = [r for r in rows if r["kind"] == "进度"]
                self.assertEqual(current["source"], "UserPromptSubmit")
                self.assertIsNone(context_card.shareable(before, context_card.pin_key(current)[:16]))
                self.assertEqual(before, h.state())
                h.event("SessionStart", source="compact")
                evidence = sessions.evidence("one", h.root, h.store, read_only=True)
                self.assertNotIn(grant, str(evidence["pins"]))
                report = dict(objective=goal, inProgress=[progress], constraints=[], nextStep="核对", verify=["git status"])
                if "register.txt" in tail:
                    ban, = [r for r in rows if r.get("factKind") == "constraint"]
                    self.assertEqual((ban["source"], ban["status"]), ("u#4", "stated"))
                    report["constraints"].append(dict(text=ban["text"], source=ban["source"]))
                    result = codex_hook.handle(dict(session_id="one", cwd=str(h.root), hook_event_name="PreToolUse",
                        tool_name="Edit", tool_input={"file_path": "register.txt"}, tool_use_id="ban"), h.store)
                    self.assertEqual(result["hookSpecificOutput"]["permissionDecision"], "deny")
                verdict = guard.evaluate(str(h.root), report, evidence)
                self.assertFalse(verdict["missingTaskFacts"])
                self.assertNotIn(grant, handoff.render(report, str(h.root), "synthetic", verdict))
                omitted = guard.evaluate(str(h.root), dict(report, inProgress=[]), evidence)
                missing, = omitted["missingTaskFacts"]
                self.assertEqual((missing["kind"], missing["text"].rstrip("。.")), ("progress", progress))

    def test_progress_requirement_and_separate_decision_remain_current(self):
        for detail in ("未经我批准不得发布。", "发布须经我批准。", "我批准发布。"):
            with self.subTest(detail=detail):
                h = self.submit("新任务：整理通知\n进度：已复核。" + detail + "禁止修改 register.txt。\n决策：保留标题。")
                pins = sessions.evidence("one", h.root, h.store)["pins"]
                self.assertIn(dict(kind="decision", text="保留标题。", source="UserPromptSubmit"), pins)
                for material in (self.export(h), str(pins)):
                    self.assertIn("已复核", material)
                    self.assertIn("保留标题。", material)
                    self.assertNotIn("我批准发布", material)
                    if detail != "我批准发布。":
                        self.assertIn(detail, material)

    def test_grant_as_progress_label_stays_only_in_the_historical_first_line(self):
        text = "进度：我批准发布。禁止修改 register.txt。"
        h = self.submit(text)
        self.assertNotIn("我批准发布", h.ask("guard card"))
        self.assertFalse([p for p in sessions.evidence("one", h.root, h.store)["pins"]
                          if p.get("kind") == "progress"])
        rows = [json.loads(line) for line in self.export(h).splitlines() if line.startswith("{")]
        historical, = [row for row in rows if "我批准发布" in row["text"]]
        self.assertIn("请求首行", historical["kind"])
        self.assertEqual((historical["text"], historical["source"]), (text, "u"))
