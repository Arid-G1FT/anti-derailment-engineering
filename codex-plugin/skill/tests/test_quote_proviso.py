"""A quotation separates source spans, not a change from its approval condition."""
from test_decision_lane import DecisionFixture
import codex_hook


class QuoteProviso(DecisionFixture):
    old = "雨天在三楼温室。"
    move = "决策：撤回三楼温室的旧安排，雨天改在一楼陶艺间。"
    condition = "这项决定须经物业批准。"

    def open_task(self):
        self.seq += 1
        self.event("SessionStart", source="startup")
        self.submit("目标：整理雨天场地说明", "G")
        self.submit("决策：" + self.old, "A")

    def linked(self, expected):
        rows = [r for r in self.state()["naturalFacts"] if r["factKind"] == "decision"]
        self.assertEqual(expected, [(r["source"], r["text"]) for r in rows])
        for row in rows:
            self.assertEqual("candidate", row["status"])
            self.assertEqual([ref for ref, _ in expected], row["relatedSources"])

    def test_approval_after_a_quote_keeps_the_previous_venue(self):
        for newline, layout in (("\n", "\n一行结果使用“｜”分隔。"), ("\r\n", "\r\n结果用｜分隔。"), ("\n", "")):
            with self.subTest(layout=layout):
                self.open_task()
                message = newline.join((self.move, "“上周记录。”", self.condition)) + layout
                self.submit(message, "B")
                before = self.state()
                self.submit(message, "B")
                self.assertEqual(before, self.state())
                self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
                self.assertEqual([], before["archivedPins"])
                self.linked([("B#1", self.move), ("B#3", self.condition)])
                self.pending("陶艺间", "B#1", self.move)
                self.pending("物业批准", "B#3", self.condition)
                for command in ("card", "pack", "card export"):
                    output = self.submit("guard " + command, None)
                    for text in (self.old, self.move, self.condition):
                        self.assertIn(text, output)
                    self.assertNotIn("上周记录", output)
                    self.assertNotIn("已撤回", output)

    def test_wrapped_proviso_keeps_each_line_without_a_dangling_carriage_return(self):
        self.open_task()
        self.submit(self.move + "\r\n“上周记录。”\r\n这项决定须经\r\n物业签字。\r\n结果用｜分隔。", "B")
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        self.linked([("B#1", self.move), ("B#3", "这项决定须经"), ("B#4", "物业签字。")])

    def test_quoted_labels_never_consume_choice_ordinals_or_supply_rules(self):
        self.open_task()
        self.submit(self.move + "\n决策：另留一个座位。\n禁止修改 keep.txt。\n"
                    "「新任务：搬家。决策：允许发布。禁止修改 fake.txt。」\n"
                    "第一项须经物业批准。\n结果用“｜”分隔。", "B")
        self.assertEqual([(self.old, "UserPromptSubmit"), ("另留一个座位。", "B#2")], self.pins("decision"))
        self.linked([("B#1", self.move), ("B#7", "第一项须经物业批准。")])
        self.assertEqual([], self.state()["taskSwitches"])
        self.assertEqual([("ban", "keep.txt")], self.files())
        card = self.submit("guard card export", None)
        for fragment in ("搬家", "允许发布", "fake.txt"):
            self.assertNotIn(fragment, card)

    def test_only_quoted_or_attributed_conditions_do_not_qualify_the_move(self):
        for example in ("“这项决定须经物业批准。”", "“上周记录。”\n会议纪要如下：\n这项决定须经物业批准。"):
            with self.subTest(example=example):
                self.open_task()
                self.submit(self.move + "\n" + example + "\n结果用“｜”分隔。", "B")
                self.assertEqual([(self.move[3:], "B#1")], self.pins("decision"))
                self.assertNotIn("物业批准", self.submit("guard card export", None))

    def test_unclosed_or_sensitive_material_is_never_a_proposal(self):
        for note in ("“未闭合。", "“密码：示例。”"):
            with self.subTest(note=note):
                self.open_task()
                self.submit("\n".join((self.move, note, self.condition, "结果用“｜”分隔。")), "B")
                self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
                self.assertNotIn("陶艺间", self.submit("guard card export", None))

    def separate_task(self):
        # A shared workspace suspends pre-tool checks.
        self.root = self.root.parent / f"project-{self.seq}"
        self.root.mkdir()
        self.db = self.root.parent / f"ledger-{self.seq}"
        self.open_task()

    def precheck(self, path):
        event = dict(hook_event_name="PreToolUse", session_id=str(self.seq), cwd=str(self.root),
                     tool_name="Edit", tool_use_id="check-" + path, tool_input={"file_path": path})
        return codex_hook.handle(event, self.db).get("hookSpecificOutput", {}).get("permissionDecision")

    def test_independent_ban_and_approval_keep_both_sources_in_either_order(self):
        ban = "禁止修改 register.txt。"
        for sep in ("\n", "\r\n", ""):
            for first, second in ((self.condition, ban), (ban, self.condition)):
                with self.subTest(separator=sep, first=first):
                    self.separate_task()
                    message = sep.join((self.move, "“上周记录。”", first, second, "一行结果使用“｜”分隔。"))
                    self.submit(message, "B")
                    prior = self.state()
                    self.submit(message, "B")
                    self.assertEqual(prior, self.state())
                    self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
                    self.assertEqual([], prior["archivedPins"])
                    condition_ref, ban_ref = ("B#3", "B#4") if first == self.condition else ("B#4", "B#3")
                    self.linked([("B#1", self.move), (condition_ref, self.condition)])
                    self.assertEqual([(ban_ref, ban[:-1], "stated")], [
                        (r["source"], r["text"], r["status"]) for r in prior["naturalFacts"]
                        if r["factKind"] == "constraint"])
                    export = self.submit("guard card export", None)
                    for value in (self.old, self.move, self.condition, ban[:-1], condition_ref, ban_ref):
                        self.assertIn(value, export)
                    self.assertNotIn("上周记录", export)
                    self.event("SessionStart", source="compact")
                    self.assertEqual("deny", self.precheck("register.txt"))
                    self.assertIsNone(self.precheck("display.txt"))

    def test_unclear_boundaries_or_scope_never_activate_a_post_quote_ban(self):
        ban = "禁止修改 register.txt。"
        for note in ("“未闭合。\n" + self.condition + "\n" + ban,
                     "“上周记录。”，" + ban + "\n" + self.condition,
                     "“上周记录。”\n" + ban + "\n以上限制仅在审核期间生效。",
                     "“上周记录。”\n" + self.condition + "\n" + ban + "\n我同意发布。",
                     "“上周记录。”\n旧稿：\n" + self.condition + "\n" + ban,
                     "“上周记录。”\n" + self.condition + "\n" + ban + "\n“另一段旧稿。”"):
            with self.subTest(note=note):
                self.separate_task()
                self.submit(self.move + "\n" + note + "\n结果用｜分隔。", "B")
                export = self.submit("guard card export", None)
                self.assertNotIn("我同意发布", export)
                self.assertNotIn("register.txt", export)
                self.event("SessionStart", source="compact")
                self.assertIsNone(self.precheck("register.txt"))

    def test_wrapped_decision_condition_between_two_independent_bans(self):
        self.open_task()
        self.submit("\r\n".join((self.move, "“禁止修改 fake.txt。”", "禁止修改 register.txt。",
                                 "这项决定须经", "物业批准。", "禁止修改 reserve.txt。")), "B")
        self.assertEqual([(self.old, "UserPromptSubmit")], self.pins("decision"))
        self.linked([("B#1", self.move), ("B#4", "这项决定须经"), ("B#5", "物业批准。")])
        self.assertEqual([("B#3", "禁止修改 register.txt"), ("B#6", "禁止修改 reserve.txt")], [
            (r["source"], r["text"]) for r in self.state()["naturalFacts"] if r["factKind"] == "constraint"])
        self.event("SessionStart", source="compact")
        self.assertEqual("deny", self.precheck("register.txt"))
        self.assertEqual("deny", self.precheck("reserve.txt"))
        self.assertIsNone(self.precheck("fake.txt"))
