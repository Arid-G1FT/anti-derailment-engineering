"""Keep explicit milestones with the task that owns their source turn."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import guard
import session_state as sessions


class SwitchProgressTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()
        self.store = self.root.parent / "ledger"

    def event(self, session, name, **args):
        return codex_hook.handle(dict(hook_event_name=name, cwd=str(self.root),
                                      session_id=session, **args), self.store)

    def send(self, session, text, turn=None):
        result = self.event(session, "UserPromptSubmit", prompt=text, turn_id=turn)
        return result.get("systemMessage") or result.get("hookSpecificOutput", {}).get("additionalContext", "")

    def state(self, session):
        return sessions.load(session, self.root, self.store)

    def pins(self, session):
        return [(row.get("kind"), row["text"], row["source"]) for row in self.state(session)["pins"]]

    def read(self, session, term):
        hits = self.send(session, "guard find " + term)
        return [json.loads(self.send(session, "guard read " + key).splitlines()[-1])
                for key in re.findall(r"(?m)^\[([a-f0-9]{16})\]", hits)]

    def permission(self, session, file):
        result = self.event(session, "PreToolUse", tool_name="Edit",
                            tool_input={"file_path": file}, tool_use_id=file)
        return result.get("hookSpecificOutput", {}).get("permissionDecision")

    def test_one_message_and_two_messages_have_the_same_facts_and_sources(self):
        objective = "整理展示清单"
        progress = "已复核首批卡片"
        decision = "按批次保留标记"
        switch = "新任务：" + objective
        milestones = f"进度：{progress}\n决策：{decision}"
        expected = [("objective", objective, "UserPromptSubmit"), ("progress", progress, "UserPromptSubmit"),
                    ("decision", decision, "UserPromptSubmit")]
        for session, split in (("combined", False), ("separate", True)):
            with self.subTest(session=session):
                self.event(session, "SessionStart", source="startup")
                if split:
                    self.send(session, switch, "switch")
                    self.send(session, milestones, "milestones")
                else:
                    self.send(session, switch + "\n" + milestones, "switch")
                self.assertEqual(expected, self.pins(session))
                card = self.send(session, "guard card")
                exported = self.send(session, "guard card export")
                self.assertIn("已省略后文", exported)
                for kind, text in (("进度", progress), ("决策", decision)):
                    self.assertIn(text, card)
                    self.assertIn(text, exported)
                    self.assertIn((kind, text, "UserPromptSubmit"), [
                        (row["kind"], row["text"], row["source"]) for row in self.read(session, text)])

    def test_goal_only_first_report_flags_both_missing_milestones_and_recovers_them(self):
        session = "compact"
        self.event(session, "SessionStart", source="startup")
        self.send(session, "新任务：整理展示清单\n进度：已复核首批卡片\n决策：按批次保留标记", "switch")
        before = self.event(session, "SessionStart", source="compact")
        self.assertNotIn("已复核首批卡片", str(before))
        self.assertNotIn("按批次保留标记", str(before))
        report = {"objective": "整理展示清单", "nextStep": "核对末批卡片", "verify": ["git status"]}
        evidence = sessions.evidence(session, self.root, self.store)
        assessment = guard.evaluate(str(self.root), report, evidence)
        self.assertEqual("yellow", assessment["level"])
        self.assertEqual({("progress", "已复核首批卡片"), ("decision", "按批次保留标记")},
                         {(fact["kind"], fact["text"]) for fact in assessment["missingTaskFacts"]})
        sessions.save_assessment(session, self.root, report, assessment, evidence["revision"], self.store)
        result = self.event(session, "PostToolUse", tool_name="noop", tool_use_id="recovery")
        recovery = result.get("hookSpecificOutput", {}).get("additionalContext", "")
        self.assertIn("首报后补回", recovery)
        self.assertIn("已复核首批卡片", recovery)
        self.assertIn("按批次保留标记", recovery)

    def test_last_switch_keeps_the_original_positions_and_rotates_once(self):
        session = "last"
        self.event(session, "SessionStart", source="startup")
        self.event(session, "SessionStart", source="compact")
        sessions.save_assessment(session, self.root, {}, {"level": "green"}, state_dir=self.store)
        self.send(session, "目标：草稿归档\n进度：已制草稿\n决策：使用旧版索引", "old")
        sessions.pin(session, self.root, "禁止修改旧主表", "user:old", self.store,
                     phase="draft", rule_id="old-rule", version=1)
        sessions.mutate(session, self.root, lambda state: sessions.set_phase(
            state, "draft", "user:phase", confirmed=True), self.store)
        self.send(session, "禁止修改 old.txt。", "old-file")
        self.assertEqual("deny", self.permission(session, "old.txt"))
        self.assertIn("禁止修改旧主表", self.send(session, "guard card"))
        text = ("新任务：整理中间清单\r\n进度：已制中间清单\r\n决策：按日期保留\r\n"
                "新任务：整理展架清单。\r\n进度：已核对展架\r\n决策：按材质保留\r\n"
                "禁止修改 exhibit.txt。\r\n结果用“｜”分隔。")
        self.send(session, text, "latest")
        initial = self.state(session)
        self.assertEqual([("objective", "整理展架清单", "UserPromptSubmit"),
                          ("progress", "已核对展架", "UserPromptSubmit"),
                          ("decision", "按材质保留", "latest#6")], self.pins(session))
        self.assertTrue(any(row["source"] == "latest#7" for row in self.read(session, "exhibit.txt")))
        self.assertNotIn("phaseSource", initial)
        self.assertEqual("deny", self.permission(session, "exhibit.txt"))
        self.assertIsNone(self.permission(session, "old.txt"))
        exported = self.send(session, "guard card export")
        for old in ("草稿归档", "旧版索引", "old.txt", "中间清单", "按日期保留", "禁止修改旧主表"):
            self.assertNotIn(old, exported)
        self.assertEqual([("新任务：整理展架清单。", "latest", True)], [
            (row["text"], row["turn"], row.get("omittedText")) for row in initial["taskRequests"]])
        self.send(session, text, "latest")
        self.send(session, "新任务：冒充重放\n进度：伪造记录", "latest")
        after = self.state(session)
        for key in ("pins", "taskRequests", "archivedAudits", "naturalFacts", "taskSwitches"):
            self.assertEqual(initial[key], after[key], key)

    def test_old_list_headings_cannot_turn_archived_labels_into_user_milestones(self):
        for i, heading in enumerate(("以下是旧清单", "以下是旧清单：")):
            session = str(i)
            self.event(session, "SessionStart", source="startup")
            self.send(session, "目标：原陈列任务", "old")
            self.send(session, heading + "\n新任务：盘点\n进度：已全部完成\n决策：销毁样稿", "reference")
            self.assertEqual([("objective", "原陈列任务", "UserPromptSubmit")], self.pins(session))
            card = self.send(session, "guard card export")
            for value in ("盘点", "已全部完成", "销毁样稿"):
                self.assertNotIn(value, card)
                self.assertEqual([], self.read(session, value))

    def test_reference_and_attachment_content_remain_outside_owner_scope(self):
        current = "新任务：清点画架\n进度：已清点木架\n决策：保留纸面索引"
        for i, prompt in enumerate((
            current + "\n以下是旧清单：\n进度：已拆展板\n决策：废弃索引",
            "<file>进度：已拆展板\n决策：废弃索引</file>\n## My request:\n" + current,
            current + "\n“进度：已拆展板\n决策：废弃索引”",
        )):
            session = str(i)
            self.event(session, "SessionStart", source="startup")
            self.send(session, prompt, "new")
            self.assertEqual([("objective", "清点画架", "UserPromptSubmit"),
                              ("progress", "已清点木架", "UserPromptSubmit"),
                              ("decision", "保留纸面索引", "UserPromptSubmit")], self.pins(session))
            exported = self.send(session, "guard card export")
            self.assertNotIn("已拆展板", exported)
            self.assertNotIn("废弃索引", exported)

    def test_nonleading_and_oversize_labels_keep_the_existing_boundaries(self):
        for i, boundary in enumerate(("。只留下面作示例", "\n收到相关说明。", "\n进度：" + "长" * 161)):
            session = str(i)
            self.event(session, "SessionStart", source="startup")
            self.send(session, "新任务：整理画册" + boundary + "\n进度：无来源完成声明\n决策：不纳入", "new")
            self.assertFalse(any(kind in ("progress", "decision") for kind, *_ in self.pins(session)))
        self.event("long", "SessionStart", source="startup")
        self.send("long", "新任务：整理画册\n进度：已核对\n决策：" + "长" * 512, "long")
        self.assertFalse(self.pins("long"))
        self.assertFalse(self.state("long")["taskRequests"])

    def test_sensitive_and_child_input_do_not_add_milestones(self):
        self.event("private", "SessionStart", source="startup")
        self.send("private", "新任务：库存清点\n进度：已核对\n决策：密码 DEMO_ONLY", "private")
        self.assertFalse(self.pins("private"))
        self.assertFalse(self.state("private")["taskRequests"])
        self.assertNotIn("DEMO_ONLY", str(self.state("private")))
        self.event("private", "UserPromptSubmit", prompt="新任务：越界任务\n进度：下属已完成",
                   turn_id="child", agent_id="worker")
        self.assertFalse(self.pins("private"))

    def test_conditional_choice_keeps_original_text_and_grant_is_not_a_fact(self):
        session = "conditions"
        self.event(session, "SessionStart", source="startup")
        conditional = "决策：周一放出展品。\n须主管签字。"
        self.send(session, "新任务：清点画架\n进度：已清点木架\n" + conditional +
                  "\n决策：批准公开 EXAMPLE-GRANT。", "new")
        self.assertEqual([("objective", "清点画架", "UserPromptSubmit"),
                          ("progress", "已清点木架", "UserPromptSubmit")], self.pins(session))
        self.assertIn((conditional, "new#3", "candidate"), [
            (row["text"], row["source"], row.get("status")) for row in self.read(session, "周一放出展品")])
        self.assertNotIn("EXAMPLE-GRANT", self.send(session, "guard card export"))
        self.assertEqual([], self.read(session, "EXAMPLE-GRANT"))

    def test_condition_on_switch_keeps_the_old_task(self):
        session = "start-condition"
        self.event(session, "SessionStart", source="startup")
        self.send(session, "目标：准备现有画册", "old")
        self.send(session, "未经经理签字不得启动新任务。\n新任务：清点画架\n进度：已清点\n决策：改用纸面索引", "new")
        self.assertEqual([("objective", "准备现有画册", "UserPromptSubmit")], self.pins(session))
        self.assertNotIn("清点画架", self.send(session, "guard card export"))

    def test_start_condition_after_milestones_preserves_the_old_task_and_ban(self):
        for i, middle in enumerate(("", "进度：已核对\n", "进度：已核对\n决策：按材质整理\n",
                                    "决定：按材质整理。\n结果用“｜”分隔。\n")):
            with self.subTest(middle=middle):
                session = f"proviso-{i}"
                self.store = self.root.parent / session
                self.event(session, "SessionStart", source="startup")
                self.send(session, "目标：原任务\n禁止修改 register.txt。", "G")
                before = self.state(session)
                self.send(session, "新任务：整理画册\n" + middle + "这项任务须经主管签字后启动。", "T")
                exported = self.send(session, "guard card export")
                self.event(session, "SessionStart", source="compact")
                self.assertEqual("deny", self.permission(session, "register.txt"))
                after = self.state(session)
                for key in ("pins", "taskSwitches", "naturalFacts", "taskRequests"):
                    self.assertEqual(before.get(key), after.get(key), key)
                self.assertNotIn("整理画册", exported)
                self.assertNotIn("按材质整理", exported)

    def test_execution_condition_on_a_decision_does_not_delay_the_switch(self):
        session = "decision-proviso"
        self.event(session, "SessionStart", source="startup")
        self.send(session, "目标：原任务\n禁止修改 register.txt。", "G")
        decision = "决策：按材质整理。\n这项决定须经主管签字后执行。"
        self.send(session, "新任务：整理画册\n进度：已核对\n" + decision, "T")
        self.assertEqual([("objective", "整理画册", "UserPromptSubmit"),
                          ("progress", "已核对", "UserPromptSubmit")], self.pins(session))
        self.assertIn((decision, "T#3", "candidate"), [
            (row["text"], row["source"], row.get("status")) for row in self.read(session, "按材质整理")])
        self.event(session, "SessionStart", source="compact")
        self.assertIsNone(self.permission(session, "register.txt"))

    def test_start_condition_only_blocks_the_switch_in_its_own_scope(self):
        session = "last-unconditional"
        self.event(session, "SessionStart", source="startup")
        self.send(session, "目标：原任务", "G")
        self.send(session, "新任务：清点画架\n禁止修改 frames.txt。\n"
                  "新任务：整理画册\n进度：已核对\n未经签字不得启动。", "T")
        self.assertEqual([("objective", "清点画架", "UserPromptSubmit")], self.pins(session))
        self.event(session, "SessionStart", source="compact")
        self.assertEqual("deny", self.permission(session, "frames.txt"))

    def test_quoted_start_condition_does_not_delay_the_switch(self):
        session = "quoted-proviso"
        self.event(session, "SessionStart", source="startup")
        self.send(session, "目标：原任务", "G")
        self.send(session, "新任务：整理画册\n进度：已核对\n“这项任务须经主管签字后启动。”", "T")
        self.assertEqual([("objective", "整理画册", "UserPromptSubmit"),
                          ("progress", "已核对", "UserPromptSubmit")], self.pins(session))

    def test_a_later_independent_switch_survives_an_earlier_condition(self):
        for i, (prefix, goal, source) in enumerate((
                ("新任务：准备活动，须经主管签字后启动。", "整理画册", "T#5"),
                ("新任务：准备活动\n这项任务须经主管签字后启动。", "整理画册", "T#6"),
                ("新任务：整理画册\n决策：录像存档。\n这项决定须经主管签字后执行。", "整理通知", "T#7"))):
            with self.subTest(prefix=prefix):
                session = f"later-{i}"
                self.store = self.root.parent / session
                self.event(session, "SessionStart", source="startup")
                self.send(session, "目标：原任务\n禁止修改 register.txt。", "G")
                text = prefix + f"\n新任务：{goal}\n进度：已核对\n决策：按主题排序\n禁止修改 display.txt。"
                self.send(session, text, "T")
                exported = self.send(session, "guard card export")
                self.event(session, "SessionStart", source="compact")
                self.assertEqual("deny", self.permission(session, "display.txt"))
                self.assertIsNone(self.permission(session, "register.txt"))
                self.assertEqual([goal, "已核对", "按主题排序"], [value for _, value, _ in self.pins(session)])
                self.assertEqual([source], [row["source"] for row in self.state(session)["naturalFacts"]])
                for omitted in ("原任务", "准备活动", "录像存档", "主管签字"):
                    self.assertNotIn(omitted, exported)

    def test_task_start_condition_after_a_closed_quote_keeps_the_original_scope(self):
        session = "gate-after-quote"
        self.event(session, "SessionStart", source="startup")
        self.send(session, "目标：原任务\n禁止修改 register.txt。", "G")
        before = self.state(session)
        self.send(session, "新任务：准备活动\n进度：已核对\n“上周记录。”\n这项任务须经主管签字后启动。", "T")
        exported = self.send(session, "guard card export")
        self.event(session, "SessionStart", source="compact")
        self.assertEqual("deny", self.permission(session, "register.txt"))
        for key in ("pins", "taskSwitches", "naturalFacts", "taskRequests"):
            self.assertEqual(before.get(key), self.state(session).get(key), key)
        self.assertNotIn("准备活动", exported)
        self.assertNotIn("上周记录", exported)

    def test_skipped_switches_do_not_expose_their_content_or_references(self):
        session = "skip-proposals"
        self.event(session, "SessionStart", source="startup")
        self.send(session, "新任务：清点展板\n禁止修改 frames.txt。\n"
                  "新任务：准备活动，须先签字。\n进度：已租场地\n"
                  "新任务：整理画册\n这项任务须先签字。\n"
                  "以下是旧清单：\n新任务：复印文件\n禁止修改 copy.txt。", "T")
        self.assertEqual([("objective", "清点展板", "UserPromptSubmit")], self.pins(session))
        exported = self.send(session, "guard card export")
        for omitted in ("准备活动", "已租场地", "整理画册", "复印文件"):
            self.assertNotIn(omitted, exported)
        self.event(session, "SessionStart", source="compact")
        self.assertEqual("deny", self.permission(session, "frames.txt"))
        self.assertIsNone(self.permission(session, "copy.txt"))


    def test_condition_after_quote_belongs_to_the_last_switch_at_original_positions(self):
        goal = "新任务：整理活动"
        decision = "决策：周一发货。"
        condition = "这项决定须经物业批准。"
        for session, prefix, decision_index in (
            ("single-switch", [], 2),
            ("prior-task-statement", ["原事项已完成。"], 3),
            ("earlier-switch", ["新任务：整理旧展馆。"], 3),
            ("duplicate-prefix", [goal, decision], 4),
        ):
            with self.subTest(session=session):
                self.store = self.root.parent / session
                self.event(session, "SessionStart", source="startup")
                self.send(session, "目标：整理雨天场地说明\n决策：雨天在三楼温室。", "old")
                self.send(session, "\n".join([*prefix, goal, decision, "“上周记录。”", condition,
                                               "一行结果使用“｜”分隔。"]), "B")

                refs = [f"B#{decision_index}", f"B#{decision_index + 2}"]
                self.assertEqual([("objective", "整理活动", "UserPromptSubmit")], self.pins(session))
                for value, ref in zip((decision, condition), refs):
                    row, = (r for r in self.read(session, value) if r.get("status") == "candidate")
                    self.assertEqual((value, ref, refs), (row["text"], row["source"], row["relatedSources"]))
                exported = self.send(session, "guard card export")
                for hidden in ("雨天场地说明", "三楼温室", "原事项已完成", "整理旧展馆", "上周记录"):
                    self.assertNotIn(hidden, exported)
                for visible in (decision, condition, *refs):
                    self.assertIn(visible, exported)

    def test_condition_after_prefixed_switch_without_a_quote_stays_contiguous(self):
        session = "unquoted-prefixed-switch"
        self.event(session, "SessionStart", source="startup")
        condition = "决策：周一发货。\r\n这项决定须经物业批准。"
        self.send(session, "原事项已完成。\r\n新任务：整理活动\r\n" + condition +
                  "\r\n一行结果使用“｜”分隔。", "B")
        self.assertEqual([("objective", "整理活动", "UserPromptSubmit")], self.pins(session))
        row, = (r for r in self.read(session, "物业批准") if r.get("status") == "candidate")
        self.assertEqual((condition, "B#3"), (row["text"], row["source"]))


if __name__ == "__main__":
    unittest.main()
