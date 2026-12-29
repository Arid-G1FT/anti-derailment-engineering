"""An owner statement can qualify a choice without rewriting a separate task or ban."""
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import behavior_check
import codex_hook
import context_card
import guard
import session_state


class DecisionFixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.root.mkdir()
        self.db = self.root.parent / "ledger"
        self.seq = 0

    def start(self, with_rule=True):
        self.seq += 1
        self.event("SessionStart", source="startup")
        self.submit("目标：整理发货安排。", "U1")
        if with_rule:
            self.submit("禁止修改 keep.txt。", "U2")

    def event(self, event, **args):
        payload = dict(session_id=str(self.seq), cwd=str(self.root), hook_event_name=event, **args)
        result = codex_hook.handle(payload, self.db)
        return result.get("systemMessage") or result.get("hookSpecificOutput", {}).get("additionalContext", "")

    def submit(self, text, turn="U3"):
        return self.event("UserPromptSubmit", prompt=text, turn_id=turn)

    def state(self):
        state = session_state.load(str(self.seq), self.root, self.db)
        keys = "pins archivedPins taskSwitches naturalFacts contextHints taskRequests revision recallRevision"
        return {key: state.get(key, []) for key in keys.split()}

    def pins(self, kind):
        return [(row["text"], row["source"]) for row in self.state()["pins"] if row["kind"] == kind]

    def files(self):
        return [row[:2] for row in behavior_check.rules(context_card.entries(
            session_state.load(str(self.seq), self.root, self.db)))]

    def pending(self, word, source, original):
        found = self.submit("guard find " + word, None)
        rows = [json.loads(self.submit("guard read " + key, None).splitlines()[-1])
                for key in re.findall(r"\[([a-f0-9]{16})\]", found)]
        self.assertIn((original, source, "candidate"), [
            (r["text"], r["source"], r.get("status")) for r in rows])
        for row in rows:
            if row["kind"] != "候选限制":
                self.assertEqual("candidate", row.get("status"), row)


class DecisionLane(DecisionFixture):
    def test_prohibition_referring_to_decision_as_object_has_its_own_source(self):
        for rule in ("禁止把这项决定发给客户", "禁止把表格发给客户", "不得把上述决定转发给同事"):
            for fmt in ("", "\n结果用“｜”分隔。", "\n结果用｜分隔。"):
                with self.subTest(rule=rule, fmt=fmt):
                    self.start(False)
                    self.submit("决策：周一发货。\n" + rule + "。" + fmt, "U2")
                    self.assertEqual([("周一发货。", "U2#1" if fmt else "UserPromptSubmit")],
                                     self.pins("decision"))
                    self.assertEqual([(rule, "U2#2", "stated")], [
                        (f["text"], f["source"], f["status"]) for f in self.state()["naturalFacts"]
                        if f["factKind"] == "constraint"])
                    self.assertIn(("limit", rule, "U2"), [(f["kind"], f["text"], f["source"])
                                                         for f in self.state()["contextHints"]])

    def test_same_line_and_multiline_old_minutes_have_no_effect(self):
        for end in ("。", "。\n", "；"):
            for fmt in ("", "结果用“｜”分隔。", "结果用｜分隔。"):
                with self.subTest(end=end, fmt=fmt):
                    self.start(False)
                    self.submit("决策：以下摘自上周的记录" + end + "决策：雨天改去旧仓库" + end + fmt, "U2")
                    self.assertEqual([], self.pins("decision"))
                    self.assertNotIn("旧仓库", self.submit("guard card export", None))
                    self.assertNotIn("旧仓库", self.submit("guard find 旧仓库", None))
        self.start(False)
        self.submit("决策：保留上周的记录。决策：雨天改去一楼。结果用“｜”分隔。", "U2")
        self.assertEqual([("保留上周的记录。", "U2#1"), ("雨天改去一楼。", "U2#2")], self.pins("decision"))

    def test_switch_conditions_reference_the_proposed_task(self):
        for prefix in ("以下新任务须主管签字后执行。", "仅当项目签字后启动。", "新任务以书面回复为准。"):
            for fmt in ("", "结果用“｜”分隔。\n", "结果用｜分隔。\n"):
                with self.subTest(prefix=prefix, fmt=fmt):
                    self.start()
                    text = fmt + prefix + "\n新任务：整理图册。"
                    self.submit(text)
                    before = self.state()
                    self.submit(text)
                    self.assertEqual(before, self.state())
                    self.assertEqual([], before["taskSwitches"])
                    self.assertEqual([("整理发货安排。", "UserPromptSubmit")], self.pins("objective"))
                    self.assertEqual([("ban", "keep.txt")], self.files())
                    self.assertNotIn("整理图册", self.submit("guard card export", None))
        self.start()
        self.submit("只有旧任务需要审批。\n新任务：整理图册。")
        self.assertEqual(["U3"], self.state()["taskSwitches"])
        self.assertEqual([("整理图册", "UserPromptSubmit")], self.pins("objective"))
        self.assertEqual([], self.files())

    def test_conditional_action_cannot_supply_unconditional_first_line(self):
        for condition in ("只有收到定金才可以发货。", "这项决定须经物业批准。", "未经确认不得发货。"):
            for fmt in ("", "\n结果用“｜”分隔。", "\n结果用｜分隔。"):
                with self.subTest(condition=condition, fmt=fmt):
                    self.start(False)
                    proposal = "决策：周一发货。\n" + condition
                    self.submit(proposal + fmt, "U2")
                    self.assertEqual([], self.pins("decision"))
                    self.pending("周一发货", "U2#1", proposal)
                    self.assertFalse(any(r["turn"] == "U2" for r in self.state()["taskRequests"]))

    def test_only_the_goal_or_progress_is_shareable(self):
        for label, kind in (("目标", "objective"), ("进度", "progress")):
            with self.subTest(label=label):
                self.start()
                choice = "决策：雨天改到露台。\n但须物业签字。"
                self.submit(label + "：整理活动。" + choice + "\n结果用“｜”分隔。")
                self.assertEqual([("整理活动。", "UserPromptSubmit")], self.pins(kind))
                self.pending("露台", "U3#2", choice)
                full = session_state.load(str(self.seq), self.root, self.db)
                for row in context_card.entries(full):
                    if context_card.shareable(full, context_card.pin_key(row)[:16]):
                        self.assertNotIn("露台", row["text"])

    def test_redacted_first_line_does_not_allow_late_replay(self):
        for first in ("决策：可以发布。", "决策：保留副本，但须主管签字。"):
            for later in ("目标：核对名单。", "新任务：核对名单。"):
                with self.subTest(first=first, later=later):
                    self.start()
                    earlier = first + "\n目标：整理图册。"
                    self.submit(earlier)
                    original = self.state()
                    self.assertEqual([("整理图册。", "UserPromptSubmit")], self.pins("objective"))
                    self.assertFalse(any(r["turn"] == "U3" for r in original["taskRequests"]))
                    self.submit(earlier)
                    self.assertEqual(original, self.state())
                    self.submit(later, "U4")
                    fresh = self.state()
                    self.submit(earlier)
                    self.assertEqual(fresh, self.state())
                    self.assertNotIn("可以发布", self.submit("guard card export", None))

    def test_quote_in_another_sentence_cannot_erase_a_file_rule(self):
        for suffix in ("", "\n结果用｜分隔。", "\n结果用“｜”分隔。"):
            with self.subTest(suffix=suffix):
                self.start()
                self.submit("禁止修改 notes.md。\n标题用‘草稿’。" + suffix)
                self.assertEqual([("ban", "keep.txt"), ("ban", "notes.md")], self.files())

    def test_conjunction_in_an_english_choice_is_not_a_condition(self):
        self.start()
        direct = "Decision: Use blue and white."
        self.submit(direct)
        self.assertEqual([("Use blue and white.", "UserPromptSubmit")], self.pins("decision"))
        conditional = "Decision: Use red and green only if the client agrees."
        self.submit(conditional, "U4")
        self.assertEqual([("Use blue and white.", "UserPromptSubmit")], self.pins("decision"))
        self.pending("red and green", "U4#1", conditional)

    def test_only_explicitly_numbered_choices_are_qualified(self):
        choices = ("周一发货。", "周二收款。", "周三开会。")
        head = "".join("决策：" + c + "\n" for c in choices)
        for scope, keep in (("第一项和第二项", 3), ("第一项与第三项", 2), ("第2项、第3项", 1),
                            ("第一项和第四项", None)):
            with self.subTest(scope=scope):
                self.start()
                self.submit(head + scope + "均须财务签字。\n结果用｜分隔。")
                self.assertEqual([(choices[keep - 1], f"U3#{keep}")] if keep else [], self.pins("decision"))
                self.assertTrue(any("须财务签字" in f["text"] and f["status"] == "candidate"
                                    for f in self.state()["naturalFacts"]))

    def test_counted_range_preserves_independent_decisions(self):
        choices = ("周一发货。", "周二收款。", "周三开会。", "周四归档。")
        for scope, size, independent in (
            ("第一、二项", 3, (3,)),
            ("前两项", 3, (3,)),
            ("前 ２ 项", 3, (3,)),
            ("前三项", 4, (4,)),
            ("后两项", 3, (1,)),
            ("决策：后两项", 4, (1, 2)),
        ):
            with self.subTest(scope=scope):
                self.start()
                head = "".join(f"决策：{c}\n" for c in choices[:size])
                tail = scope + "须经主管签字。"
                self.submit(head + tail + "\n结果用“｜”分隔。", "T")
                expected = [(choices[i - 1], f"T#{i}") for i in independent]
                self.assertEqual(expected, self.pins("decision"))
                self.assertTrue(any(tail in row["text"] and row["status"] == "candidate"
                                    for row in self.state()["naturalFacts"]))
                for original, source in expected:
                    found = self.submit("guard find " + source, None)
                    rows = [json.loads(self.submit("guard read " + key, None).splitlines()[-1])
                            for key in re.findall(r"\[([a-f0-9]{16})\]", found)]
                    self.assertIn((original, source), [(row["text"], row["source"]) for row in rows])
                    for cmd in ("guard pack", "guard card export"):
                        card = self.submit(cmd, None)
                        self.assertTrue(any(original in line and source in line for line in card.splitlines()))

    def test_trailing_count_keeps_the_original_decisions_and_condition(self):
        choices = ("周一发货。", "周二收款。", "周三开会。")
        head = "".join(f"决策：{choice}\n" for choice in choices)
        for tail, keep in (
            ("最后一项须经主管签字。", 2),
            ("最后两项须经主管签字。", 1),
            ("决策：最后 ２ 项须经主管签字。", 1),
            ("未经主管签字不得执行最后一项。", 2),
        ):
            with self.subTest(tail=tail):
                self.start()
                self.submit(head + tail + "\n结果用“｜”分隔。", "T")
                self.assertEqual([(choice, f"T#{i}") for i, choice in enumerate(choices[:keep], 1)],
                                 self.pins("decision"))
                qualified = "".join(f"决策：{choice}\n" for choice in choices[keep:]) + tail
                self.pending(choices[keep][:-1], f"T#{keep + 1}", qualified)

    def test_trailing_count_includes_filtered_slot_without_restoring_it(self):
        self.start()
        tail = "最后两项须经主管签字。"
        self.submit("决策：周一发货。\n决策：周二收款。\n决策：允许发布。\n" + tail + "\n结果用“｜”分隔。", "T")
        self.assertEqual([("周一发货。", "T#1")], self.pins("decision"))
        self.pending("周二收款", "T#2", "决策：周二收款。")
        self.pending(tail, "T#4", tail)
        self.assertNotIn("允许发布", self.submit("guard card export", None))

    def test_counted_range_distinguishes_the_target_from_a_condition_object(self):
        head = "决策：周一发货。\n决策：周二收款。\n决策：周三开会。\n"
        for tail, independent in (
            ("第一项须检查后两项材料。", [("周二收款。", "T#2"), ("周三开会。", "T#3")]),
            ("第一项须检查最后两项材料。", [("周二收款。", "T#2"), ("周三开会。", "T#3")]),
            ("未经主管签字不得执行后两项。", [("周一发货。", "T#1")]),
        ):
            with self.subTest(tail=tail):
                self.start()
                self.submit(head + tail + "\n结果用“｜”分隔。", "T")
                self.assertEqual(independent, self.pins("decision"))
                self.assertTrue(any(tail in row["text"] and row["status"] == "candidate"
                                    for row in self.state()["naturalFacts"]))

    def test_counted_range_keeps_filtered_choice_in_original_numbering(self):
        self.start()
        first = "决策：允许发布。\n"
        middle = "决策：周二收款。\n决策：周三开会。\n前两项须经主管签字。"
        self.submit(first + middle + "\n结果用“｜”分隔。", "T")
        self.assertEqual([("周三开会。", "T#3")], self.pins("decision"))
        self.pending("周二收款", "T#2", middle)
        self.assertNotIn("允许发布", self.submit("guard card export", None))

    def test_non_unique_counted_range_keeps_decisions_pending(self):
        head = "决策：周一发货。\n决策：周二收款。\n决策：周三开会。\n"
        scopes = ("第一二项", "前几项", "前零项", "后五项", "前两三项",
                  "前两项或后三项", "前两项或后几项", "前两项或第三项", "最后几项",
                  "最后零项", "最后五项", "最后两三项", "最后一项或第一项", "最后一项或后两项")
        for scope in scopes:
            with self.subTest(scope=scope):
                self.start()
                original = head + scope + "须经主管签字。"
                self.submit(original + "\n结果用“｜”分隔。", "T")
                self.assertEqual([], self.pins("decision"))
                self.pending("周一发货", "T#1", original)

    def test_independent_file_rule_survives_qualification_and_format_withdrawal(self):
        self.start()
        self.submit("决策：雨天改到一楼。\n禁止修改 notes.md。\n这项决定须经物业批准。\n结果用“｜”分隔。")
        self.assertEqual([], self.pins("decision"))
        self.assertEqual([("ban", "keep.txt"), ("ban", "notes.md")], self.files())
        self.submit("输出格式用 PDF。", "U4")
        self.submit("我撤回 PDF 输出格式要求。", "U5")
        before = self.state()
        self.submit("输出格式用 PDF。", "U4")
        self.assertEqual(before, self.state())
        self.assertEqual([("U4#1", "superseded"), ("U5#1", "withdrawn")],
                         [(r["source"], r["status"]) for r in before["naturalFacts"] if r.get("slot") == "format"])

    def test_original_ordinals_survive_a_filtered_decision(self):
        for sep in ("。", "；", "。\n", "。\r\n"):
            with self.subTest(sep=sep):
                self.start()
                head = "决策：允许发布" + sep
                tail = sep.join(("决策：周二发货", "决策：周三收款", "第二项须经主管签字")) + "。"
                self.submit(head + tail + "结果用“｜”分隔。")
                self.assertEqual([("周三收款" + sep.strip(), "U3#3")], self.pins("decision"))
                self.pending("周二发货", "U3#2", tail)
                self.assertNotIn("允许发布", self.submit("guard card export", None))
                self.assertNotIn("允许发布", self.submit("guard find 允许发布", None))
        self.start()
        self.submit("决策：允许发布。决策：整理意见。第一项须经主管签字。结果用｜分隔。")
        self.assertEqual([("整理意见。", "U3#2")], self.pins("decision"))
        self.assertFalse(any(f["factKind"] == "decision" for f in self.state()["naturalFacts"]))

    def test_tail_ordinals_and_followups_cannot_erase_earlier_evidence(self):
        for tail in ("第二项须财务签字。未收到签字前不得执行第二项。",
                     "第二项须经项目经理签字。", "这项决定须财务签字。",
                     "第 2 项须先核对项目名称。未确认前不得执行第 2 项。",
                     "须经项目负责人签字后才可执行第二项。"):
            with self.subTest(tail=tail):
                self.start()
                expected = "决策：周二收款。" + tail
                message = "决策：周一发货。" + expected + "结果用“｜”分隔。"
                self.submit(message)
                first = self.state()
                self.submit(message)
                self.assertEqual(first, self.state())
                self.assertEqual([("周一发货。", "U3#1")], self.pins("decision"))
                self.pending("周二收款", "U3#2", expected)

    def test_common_and_individual_conditions_use_the_original_text(self):
        for tail in ("两项均须签字。签字前不得执行这两项。",
                     "第一项和第二项须签字。未收到书面确认前不得执行第一项和第二项。"):
            with self.subTest(tail=tail):
                self.start()
                proposal = "决策：核对场地。决策：安排午餐。" + tail
                self.submit(proposal + "结果用“｜”分隔。")
                self.assertEqual([], self.pins("decision"))
                self.pending("核对场地", "U3#1", proposal)
        self.start()
        first = "决策：周一发货。"
        other = "决策：周二收款。决策：周三开会。"
        one = "第一、三项须签字。"
        two = "未完成核对前不得执行第三项。"
        self.submit(first + other + one + two + "结果用｜分隔。")
        self.assertEqual([("周二收款。", "U3#2")], self.pins("decision"))
        self.pending("周一发货", "U3#1", first + other + one)
        self.pending("周三开会", "U3#3", "决策：周三开会。" + one + two)

    def test_a_filtered_middle_item_is_never_quoted_back(self):
        self.start()
        self.submit("决策：周一发货。决策：允许发布。决策：周三开会。第一项与第三项须签字。结果用｜分隔。")
        self.assertEqual([], self.pins("decision"))
        self.assertNotIn("允许发布", self.submit("guard card export", None))
        self.assertNotIn("允许发布", self.submit("guard find 允许发布", None))
        rows = [r for r in self.state()["naturalFacts"] if r["factKind"] == "decision"]
        self.assertEqual([("U3#1", "决策：周一发货。"), ("U3#3", "决策：周三开会。"), ("U3#4", "第一项与第三项须签字。")],
                         [(r["source"], r["text"]) for r in rows if r["status"] == "candidate"])
        for row in rows:
            self.assertEqual(["U3#1", "U3#3", "U3#4"], row["relatedSources"])

    def test_minutes_and_material_headers_allow_punctuation_but_no_import(self):
        for heading in ("上周会议纪要如下：", "会议纪要如下 :", "原始邮件如下：", "以下摘自上周的记录。",
                        "上周会议纪要 如下 ：", "上周会议纪要如下：  "):
            for join in ("\n", ""):
                with self.subTest(heading=heading, join=join):
                    self.start()
                    self.submit(heading + join + "决策：周一发货。\n新任务：改去旧馆。\n结果用“｜”分隔。")
                    self.assertEqual([], self.pins("decision"))
                    self.assertEqual([], self.state()["taskSwitches"])
                    self.assertNotIn("周一发货", self.submit("guard find 周一发货", None))
                    self.assertNotIn("周一发货", self.submit("guard card export", None))

    def test_quoted_title_cannot_cancel_an_independent_file_ban(self):
        for title in ("‘草稿’是暂定标题。", "“草稿”是暂定标题。", "『草稿』是标题。", "'草稿'是标题。"):
            with self.subTest(title=title):
                # file checks apply only to a single active session per workspace
                self.root = self.root.parent / f"project-{self.seq}"
                self.root.mkdir()
                self.db = self.root.parent / f"ledger-{self.seq}"
                self.start()
                self.assertFalse(session_state.load(str(self.seq), self.root, self.db)["shared"])
                self.submit("禁止修改 notes.md。\n" + title + "\n结果用｜分隔。")
                self.assertEqual([("ban", "keep.txt"), ("ban", "notes.md")], self.files())
                self.event("SessionStart", source="compact")
                payload = dict(hook_event_name="PreToolUse", session_id=str(self.seq), cwd=str(self.root),
                               tool_use_id="probe", tool_name="Edit", tool_input={"file_path": "notes.md"})
                result = codex_hook.handle(payload, self.db)
                self.assertEqual("deny", result["hookSpecificOutput"]["permissionDecision"])

    def test_nouns_and_prerequisites_have_distinct_task_scopes(self):
        for objective in ("整理验收条件", "核对项目经理名单", "检查条件清单", "汇总申请条件与项目需求"):
            with self.subTest(objective=objective):
                self.start()
                self.submit("新任务：" + objective + "。结果用｜分隔。")
                self.assertEqual(["U3"], self.state()["taskSwitches"])
                self.assertEqual([(objective, "UserPromptSubmit")], self.pins("objective"))
                self.assertEqual([], self.files())
        for text in ("新任务：整理资料，须项目经理签字后执行。", "新任务：整理资料。这项任务须经主管签字后执行。",
                     "以下新任务须主管签字后执行。新任务：整理资料。"):
            with self.subTest(text=text):
                self.start()
                self.submit(text + "结果用“｜”分隔。")
                self.assertEqual([], self.state()["taskSwitches"])
                self.assertEqual([("ban", "keep.txt")], self.files())
                self.assertNotIn("整理资料", self.submit("guard card export", None))
        self.start()
        self.submit("决策：汇总验收条件。决策：项目经理负责核对。结果用“｜”分隔。")
        self.assertEqual([("汇总验收条件。", "U3#1"), ("项目经理负责核对。", "U3#2")], self.pins("decision"))

    def test_a_closed_quote_preserves_the_owner_prefix_only(self):
        for lead, expected in (("决策：周一发货。", [("周一发货。", "U3#1")]),
                               ("决策：允许发布。", []), ("结果用｜分隔。", [])):
            with self.subTest(lead=lead):
                self.start()
                self.submit(lead + "\n禁止修改 notes.md。\n‘禁止修改 draft.md。’是引用。\n结果用｜分隔。")
                self.assertEqual([("ban", "keep.txt"), ("ban", "notes.md")], self.files())
                self.assertEqual(expected, self.pins("decision"))
                self.assertNotIn("draft.md", self.submit("guard card export", None))
                self.assertNotIn("允许发布", self.submit("guard card export", None))

    def test_a_decision_label_cannot_promote_a_quoted_grant(self):
        self.start()
        self.submit("禁止修改 notes.md。\n决策：‘允许发布’。\n结果用｜分隔。")
        self.assertEqual([], self.pins("decision"))
        self.assertEqual([("ban", "keep.txt"), ("ban", "notes.md")], self.files())
        self.assertNotIn("允许发布", self.submit("guard card export", None))

    def test_a_condition_on_starting_the_task_may_itself_be_a_prohibition(self):
        for condition in ("未经主管签字不得启动新任务。", "旧任务已完成，新任务须经理签字后执行。"):
            with self.subTest(condition=condition):
                self.start()
                self.submit(condition + "\n新任务：整理资料。结果用｜分隔。")
                self.assertEqual([], self.state()["taskSwitches"])
                self.assertEqual([("ban", "keep.txt")], self.files())
                self.assertNotIn("整理资料", self.submit("guard card export", None))
        self.start()
        self.submit("新任务：整理资料。未经主管签字不得启动这项任务。结果用｜分隔。")
        self.assertEqual([], self.state()["taskSwitches"])
        self.assertEqual([("ban", "keep.txt")], self.files())
        self.start()
        self.submit("未经主管签字不得启动旧任务。\n新任务：整理资料。结果用｜分隔。")
        self.assertEqual(["U3"], self.state()["taskSwitches"])
        self.assertEqual([], self.files())


class WithdrawnDecisions(DecisionFixture):
    old = "雨天在三楼温室。"
    move = "撤回三楼温室的旧安排，雨天改在一楼陶艺间。"
    staff = "另为一位值班员留位。"

    def open_task(self, original=None):
        self.seq += 1
        self.event("SessionStart", source="startup")
        self.submit("目标：整理雨天场地说明", "U1")
        self.submit(original or "决策：" + self.old, "U2")

    def lookup(self, word):
        found = self.submit("guard find " + word, None)
        return [json.loads(self.submit("guard read " + key, None).splitlines()[-1])
                for key in re.findall(r"\[([a-f0-9]{16})\]", found)]

    def check_move(self, separator, recalled):
        self.open_task()
        message = f"决策：{self.move}\n决策：{self.staff}\n一行结果使用{separator}分隔。"
        self.submit(message)
        before = self.state()
        self.submit(message)
        self.submit("决策：" + self.old, "U2")
        self.assertEqual(before, self.state())
        expected = [(self.move, "U3#1"), (self.staff, "U3#2")]
        self.assertEqual(expected, self.pins("decision"))
        self.assertEqual([self.old], [p["text"] for p in before["archivedPins"]])
        for cmd in ("card", "pack", "card export"):
            output = self.submit("guard " + cmd, None)
            for text, ref in expected:
                self.assertIn(text, output)
                self.assertIn(ref, output)
            for line in output.splitlines():
                if self.old in line:
                    self.assertEqual("card export", cmd)
                    self.assertIn("已撤回", line)
        for text, ref in expected:
            self.assertIn((text, ref), [(r["text"], r["source"]) for r in self.lookup(ref) if r["kind"] == "决策"])
        history, = self.lookup(self.old)
        self.assertEqual(("决策：" + self.old, "U2"), (history["text"], history["source"]))
        self.assertIn("已撤回", history["kind"])
        self.assertNotIn(self.move, self.event("SessionStart", source="compact"))
        evidence = session_state.evidence(str(self.seq), self.root, self.db, read_only=True)
        report = dict(sessionId=str(self.seq), epoch=evidence["epoch"], objective="整理雨天场地说明",
                      decisions=recalled, nextStep="在聊天内整理说明", verify=["git status"])
        result = guard.evaluate(str(self.root), report, evidence)
        session_state.save_assessment(str(self.seq), self.root, report, result, evidence["revision"], self.db)
        missed = expected if recalled == [self.old] else []
        self.assertEqual(missed, [(p["text"], p["source"]) for p in result["missingTaskFacts"]])
        self.assertIn("复核关键决策" if missed else "本次核对一致", self.submit("guard panel", None))

    def test_quoted_separator_does_not_require_the_withdrawn_site(self):
        self.check_move("“｜”", [self.move, self.staff])

    def test_bare_separator_flags_both_missing_updates(self):
        self.check_move("｜", [self.old])

    def test_same_venue_for_another_event_and_ban_on_same_turn_survive(self):
        self.open_task("决策：雨天在三楼温室。决策：晴天在三楼温室。\n禁止修改 notes.md。\n结果用｜分隔。")
        self.submit("决策：" + self.move + "\n结果用“｜”分隔。")
        self.assertEqual([("晴天在三楼温室。", "U2#2"), (self.move, "U3#1")], self.pins("decision"))
        self.assertEqual([("ban", "notes.md")], self.files())
        history, = self.lookup(self.old)
        self.assertIn("已撤回", history["kind"])
        self.assertIn("U2#1", str(history))
        self.assertNotIn("U2#2", str(history))
        self.submit("新任务：整理手册。", "U4")
        self.assertNotIn("温室", self.submit("guard card export", None))
        self.assertEqual([], self.lookup(self.old))
        self.assertEqual([], self.files())

    def check_switch_excerpt(self, prefix, source, legacy=False):
        self.seq += 1
        self.event("SessionStart", source="startup")
        original = "新任务：整理场地。决策：" + self.old + "结果用｜分隔。"
        self.submit(prefix + original, "A")
        if legacy:
            session_state.mutate(str(self.seq), self.root,
                                 lambda state: state["taskRequests"][-1].pop("sourceOffset", None), self.db)
        self.submit(f"决策：{self.move}\n一行结果使用“｜”分隔。", "B")

        archived, = self.state()["archivedPins"]
        self.assertEqual((self.old, source, "B#1"),
                         (archived["text"], archived["source"], archived["supersededBy"]))
        self.assertEqual([(self.move, "B#1")], self.pins("decision"))

        found = self.submit("guard find " + self.old, None)
        history, = self.lookup(self.old)
        exported = self.submit("guard card export", None)
        excerpt, = (row for line in exported.splitlines() if line.startswith("{")
                    if (row := json.loads(line))["source"] == "A")
        self.assertEqual(("A", original), (history["source"], history["text"]))
        self.assertEqual(history, excerpt)
        if legacy:
            self.assertNotIn("withdrawnDecisions", history)
        else:
            self.assertIn("已撤回", found)
            self.assertIn("已撤回", history["kind"])
            self.assertEqual({source: "B#1"}, history["withdrawnDecisions"])

    def test_double_switch_marks_archived_decision_at_its_original_source(self):
        self.check_switch_excerpt("新任务：整理通知。", "A#3")

    def test_single_switch_marks_archived_decision_at_zero_offset(self):
        self.check_switch_excerpt("", "A#2")

    def test_legacy_excerpt_without_an_offset_does_not_guess_a_source(self):
        self.check_switch_excerpt("", "A#2", legacy=True)

    def test_a_second_move_replaces_the_current_site_only(self):
        self.open_task("决策：签到在东厅。\n决策：预留两把椅子。")
        self.submit("决定：撤回东厅的旧安排，签到改到西厅。")
        self.submit("决定：撤回西厅的旧安排，签到改在北门。\n结果用｜分隔。", "U4")
        self.assertEqual([("预留两把椅子。", "UserPromptSubmit"), ("撤回西厅的旧安排，签到改在北门。", "U4#1")],
                         self.pins("decision"))
        self.assertEqual(["签到在东厅。", "撤回东厅的旧安排，签到改到西厅。"],
                         [r["text"] for r in self.state()["archivedPins"]])

    def test_a_location_alone_does_not_choose_between_two_events(self):
        self.open_task("决策：签到在东厅。\n决策：午餐在东厅。")
        self.submit("决策：撤回东厅的旧安排。\n结果用｜分隔。")
        self.assertEqual([("签到在东厅。", "UserPromptSubmit"), ("午餐在东厅。", "UserPromptSubmit")],
                         self.pins("decision"))
        self.assertEqual([], self.state()["archivedPins"])
        self.assertIn(("决策：撤回东厅的旧安排。", "U3#1", "candidate"), [
            (r["text"], r["source"], r.get("status")) for r in self.lookup("撤回东厅")])

    def test_a_related_site_name_or_manual_rule_is_not_the_named_decision(self):
        self.open_task("决策：雨天在三楼温室附近。\n决策：雨天不在三楼温室。")
        session_state.pin(str(self.seq), self.root, self.old, "user:manual", self.db, kind="decision")
        self.submit("决策：" + self.move + "\n结果用｜分隔。")
        self.assertEqual([("雨天在三楼温室附近。", "UserPromptSubmit"), ("雨天不在三楼温室。", "UserPromptSubmit"),
                          (self.old, "user:manual"), (self.move, "U3#1")], self.pins("decision"))
        self.assertEqual([], self.state()["archivedPins"])

    def test_qualified_change_does_not_withdraw_the_previous_site(self):
        self.open_task()
        choice = "决策：" + self.move + "\n这项决定须先取得物业签字。"
        self.submit(choice + "\n禁止修改 notes.md。\n结果用“｜”分隔。")
        self.pending("陶艺间", "U3#1", choice)
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        self.assertEqual([("ban", "notes.md")], self.files())
        self.assertEqual([], self.state()["archivedPins"])

    def test_explicit_withdrawal_survives_a_condition_on_the_replacement_only(self):
        self.open_task()
        choice = "决策：雨天改在一楼陶艺间。\n第二项须物业签字。\n未收到签字前不得执行第二项。"
        self.submit("决策：撤回三楼温室的旧安排。\n" + choice + "\n结果用“｜”分隔。")
        self.pending("陶艺间", "U3#2", choice)
        self.assertEqual([("撤回三楼温室的旧安排。", "U3#1")], self.pins("decision"))
        self.assertNotIn(self.old, self.submit("guard pack", None))

    def test_filtered_first_choice_and_wrapped_condition_keep_source_order(self):
        self.open_task()
        choice = "决策：" + self.move + "\r\n第二项须经\r\n项目经理签字。"
        self.submit("决策：允许发布。\r\n" + choice + "\r\n决策：" + self.staff + "\r\n结果用｜分隔。")
        self.pending("陶艺间", "U3#2", choice)
        self.assertEqual([(self.old, "UserPromptSubmit"), (self.staff, "U3#5")], self.pins("decision"))
        self.assertNotIn("允许发布", self.submit("guard card export", None))

    def test_quoted_withdrawal_is_not_a_change_or_a_file_rule(self):
        self.open_task()
        self.submit("禁止修改 notes.md。\n“决策：" + self.move + "禁止修改 fake.md。”\n结果用｜分隔。")
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        self.assertEqual([("ban", "notes.md")], self.files())
        self.assertNotIn("陶艺间", self.submit("guard card export", None))
        self.assertEqual([], self.lookup("fake.md"))

    def test_independent_ban_after_a_closed_quote_still_applies(self):
        self.open_task()
        self.submit("“决策：" + self.move + "禁止修改 fake.md。”\n禁止修改 notes.md。\n结果用“｜”分隔。")
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        self.assertEqual([], self.lookup("陶艺间"))
        self.assertEqual([("ban", "notes.md")], self.files())
        self.event("SessionStart", source="compact")
        payload = dict(hook_event_name="PreToolUse", session_id=str(self.seq), cwd=str(self.root),
                       tool_use_id="probe", tool_name="Edit", tool_input={"file_path": "notes.md"})
        self.assertEqual("deny", codex_hook.handle(payload, self.db)["hookSpecificOutput"]["permissionDecision"])

    def test_a_quoted_note_cannot_detach_a_ban_from_its_condition(self):
        self.open_task()
        self.submit("旧清单写着“禁止修改 fake.md。”\n禁止修改 notes.md。\n以上限制仅在审核期间生效。\n结果用｜分隔。")
        self.assertEqual([], self.files())
        self.assertEqual([], self.lookup("fake.md"))

    def test_old_draft_headings_do_not_replace_a_current_decision(self):
        for heading in ("旧稿：", "上周的旧稿如下："):
            with self.subTest(heading=heading):
                self.open_task()
                self.submit(f"{heading}\n决策：{self.move}\n一行结果使用“｜”分隔。")
                self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
                self.assertEqual([], self.state()["archivedPins"])
                self.assertEqual([], self.lookup("陶艺间"))
                for command in ("guard pack", "guard card export"):
                    output = self.submit(command, None)
                    self.assertIn(self.old, output)
                    self.assertNotIn("陶艺间", output)

    def test_old_draft_cannot_switch_tasks_or_authorize_an_edit(self):
        self.open_task()
        self.submit("禁止修改 notes.md。", "U4")
        self.submit("旧稿：\n新任务：清理引文。\n我授权修改 notes.md。\n禁止修改 quoted.md。", "U5")
        self.assertEqual([], self.state()["taskSwitches"])
        self.assertEqual([("ban", "notes.md")], self.files())
        self.assertEqual([], self.lookup("quoted.md"))
        self.event("SessionStart", source="compact")
        payload = dict(hook_event_name="PreToolUse", session_id=str(self.seq), cwd=str(self.root),
                       tool_name="Edit", tool_use_id="probe", tool_input={"file_path": "notes.md"})
        self.assertEqual("deny", codex_hook.handle(payload, self.db)["hookSpecificOutput"]["permissionDecision"])

    def test_old_draft_as_request_object_or_literal_title_stays_in_scope(self):
        self.open_task()
        examples = ("请整理旧稿", "请帮我生成一张写着'旧稿：'的封面")
        for turn, text in zip(("U4", "U5"), examples):
            with self.subTest(text=text):
                self.submit(text + "。", turn)
                self.assertIn((text, turn + "#1"), [
                    (row["text"], row["source"]) for row in self.state()["naturalFacts"] if row["factKind"] == "goal"
                ])

    def test_rejected_or_reported_update_cannot_retire_a_pin(self):
        self.open_task()
        message = "决策：" + self.move + "\n结果用“｜”分隔。"
        self.submit(message, "bad#turn")
        self.submit(message + "\n密码：示例", "U4")
        self.submit(message + "字" * 512, "U5")
        self.submit("上周会议纪要如下：\n" + message, "U6")
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        self.assertEqual([], self.state()["archivedPins"])
        self.assertEqual([], self.lookup("陶艺间"))


class DecisionPrerequisites(DecisionFixture):
    old = "雨天在三楼温室。"
    proposal = "决策：撤回三楼温室的旧安排，雨天改在一楼陶艺间。"
    layout = "一行结果使用“｜”分隔。"

    def setUp(self):
        super().setUp()
        self.seq += 1
        self.event("SessionStart", source="startup")
        self.submit("目标：整理雨天场地说明", "G")
        self.submit("决策：" + self.old, "A")

    def check_proviso(self, text, layout=None):
        message = text + "\n" + (layout or self.layout)
        self.submit(message, "B")
        first = self.state()
        self.submit(message, "B")
        self.assertEqual(first, self.state())
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        self.assertEqual([], first["archivedPins"])
        self.assertFalse(any(r["turn"] == "B" for r in first["taskRequests"]))
        self.pending("陶艺间", "B#1", text)
        for command in ("card", "pack", "card export"):
            rendered = self.submit("guard " + command, None)
            self.assertIn(json.dumps(text, ensure_ascii=False), rendered)
            self.assertIn(self.old, rendered)
            self.assertIn("B#1", rendered)

    def test_approval_required_by_the_owner(self):
        self.check_proviso(self.proposal + "\n这项决定须经我同意。")

    def test_execution_only_after_consent(self):
        self.check_proviso(self.proposal + "\n只有我同意后才可执行。")

    def test_no_execution_before_approval(self):
        self.check_proviso(self.proposal + "\n未获我批准前不得执行。")

    def test_consent_qualifies_an_inline_choice(self):
        self.check_proviso(self.proposal[:-1] + "，须先征得我同意。", "一行结果使用｜分隔。")

    def test_a_wrapped_consent_clause_keeps_its_original_range(self):
        self.check_proviso(self.proposal + "\r\n这项决定须经\r\n我同意。")

    def test_consent_is_not_a_grant_in_english_either(self):
        self.check_proviso(self.proposal + "\nOnly if I approve.")

    def test_filtered_approval_keeps_its_ordinal_and_an_independent_ban(self):
        second = self.proposal + "\n第二项须经我批准。\n未经我同意不得执行第二项。"
        self.submit("决策：我批准发布。\n" + second + "\n决策：保留两个座位。\n禁止修改 notes.md。\n" + self.layout, "B")
        self.assertEqual([(self.old, "UserPromptSubmit"), ("保留两个座位。", "B#5")], self.pins("decision"))
        self.pending("陶艺间", "B#2", second)
        self.assertEqual([("ban", "notes.md")], self.files())
        self.assertNotIn("我批准发布", self.submit("guard card export", None))

    def test_approval_of_an_unrelated_action_cannot_reappear_in_a_candidate(self):
        condition = "第一项须经我同意。"
        self.submit(self.proposal + "\n我批准发布。\n" + condition + "\n" + self.layout, "B")
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        self.assertEqual([("B#1", self.proposal), ("B#3", condition)], [
            (r["source"], r["text"]) for r in self.state()["naturalFacts"] if r["status"] == "candidate"])
        self.assertNotIn("我批准发布", self.submit("guard card export", None))
        self.assertNotIn("我批准发布", self.submit("guard find 我批准发布", None))

    def test_real_grant_joined_to_a_condition_neither_leaks_nor_activates_the_move(self):
        self.submit(self.proposal + "\n这项决定须经我同意，我批准发布。\n" + self.layout, "B")
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        self.assertTrue(any(r["source"] == "B#1" and r["status"] == "candidate"
                            for r in self.state()["naturalFacts"]))
        self.assertNotIn("我批准发布", self.submit("guard card export", None))
        self.assertNotIn("我批准发布", self.submit("guard find 我批准发布", None))

    def test_choice_label_cannot_turn_an_actual_grant_into_a_proviso(self):
        self.submit("决策：我同意发布，前提是主管确认。\n决策：仍需签字，我授权提交。\n"
                    "Decision: I approve shipment if payment arrives.\n" + self.layout, "B")
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        for grant in ("我同意发布", "我授权提交", "I approve shipment"):
            self.assertNotIn(grant, str(self.state()))
            self.assertNotIn(grant, self.submit("guard card export", None))

    def test_named_prerequisite_is_not_an_assertion_of_consent(self):
        self.check_proviso(self.proposal + "\n这项决定以我同意为前提。")

    def test_a_request_for_consent_is_not_a_grant(self):
        self.check_proviso(self.proposal + "\n请先征得我同意再执行。")

    def test_an_affirmative_grant_after_a_non_owner_condition_still_blocks_activation(self):
        self.submit(self.proposal + "\n这项决定须物业批准，我同意发布。\n" + self.layout, "B")
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        self.assertNotIn("我同意发布", self.submit("guard card export", None))
        self.assertTrue(any(r["source"] == "B#1" and r["status"] == "candidate"
                            for r in self.state()["naturalFacts"]))

    def test_a_second_grant_is_not_evidence_of_the_condition(self):
        self.submit("决策：我已同意发布。\n" + self.proposal + "\n第二项须经我批准，同时允许发布。\n" + self.layout, "B")
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        self.pending("陶艺间", "B#2", self.proposal)
        self.assertNotIn("发布", self.submit("guard card export", None))
        self.assertNotIn("发布", str(self.state()))


if __name__ == "__main__":
    unittest.main()
