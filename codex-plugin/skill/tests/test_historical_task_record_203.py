"""Issue #203 through Codex's user-prompt, compaction and pre-tool hooks."""
from itertools import product
import unittest

import test_withdraw
import context_card
import withdraw


CURRENT = "禁止修改 schedule-current.txt。"
HISTORICAL = "禁止修改 schedule-old.txt。"
ADDED = "禁止修改 schedule-added.txt。"
HEADING = "旧任务记录："


class HistoricalTaskRecordTests(unittest.TestCase):
    def fixture(self, current=True):
        hook = test_withdraw.LocalReview()
        hook.setUp()
        self.addCleanup(hook.doCleanups)
        if current:
            hook.ask("目标：整理棋赛赛程\n" + CURRENT, "current")
        return hook

    def assert_checks(self, hook, *denied):
        hook.event("SessionStart", source="compact")
        for path in ("schedule-current.txt", "schedule-old.txt", "schedule-added.txt", "free.txt"):
            check = hook.event("PreToolUse", tool_name="Edit", tool_use_id=path,
                               tool_input={"file_path": path})
            expected = "deny" if path in denied else None
            self.assertEqual(check.get("hookSpecificOutput", {}).get("permissionDecision"), expected, path)
        self.assertFalse(list(hook.root.glob("*.txt")))

    def assert_current_source(self, hook):
        state = hook.state()
        self.assertEqual([pin["text"] for pin in state["pins"] if pin["kind"] == "objective"], ["整理棋赛赛程"])
        rule, original = withdraw.target(state, "current#2")
        self.assertEqual((rule["source"], original), ("current#2", CURRENT))

    def assert_historical_absent(self, hook):
        self.assertFalse(any("schedule-old.txt" in row["text"] for row in context_card.entries(hook.state())))

    def test_heading_owns_the_old_sentence(self):
        for heading in (HEADING, "## 旧任务记录"):
            with self.subTest(heading=heading):
                hook = self.fixture()
                hook.ask(heading + "\n" + HISTORICAL, "history")
                self.assert_checks(hook, "schedule-current.txt")
                self.assert_historical_absent(hook)
                self.assert_current_source(hook)

    def test_independent_ban_on_each_side_of_the_record(self):
        for prompt in (
            ADDED + "\n" + HEADING + "\n" + HISTORICAL,
            HEADING + "\n“" + HISTORICAL + "”\n" + ADDED,
            "旧清单写着“" + HISTORICAL + "”\n" + ADDED,
        ):
            with self.subTest(prompt=prompt):
                hook = self.fixture()
                hook.ask(prompt, "history")
                self.assert_checks(hook, "schedule-current.txt", "schedule-added.txt")
                self.assert_historical_absent(hook)
                self.assert_current_source(hook)

    def test_separate_owner_turn_and_real_switch(self):
        hook = self.fixture()
        hook.ask(HEADING + "\n" + HISTORICAL, "history")
        hook.ask(ADDED, "added")
        self.assert_checks(hook, "schedule-current.txt", "schedule-added.txt")
        self.assert_historical_absent(hook)
        hook.ask("新任务：整理候场名单\n" + HISTORICAL, "new")
        self.assert_checks(hook, "schedule-old.txt")
        state = hook.state()
        self.assertEqual([pin["text"] for pin in state["pins"] if pin["kind"] == "objective"], ["整理候场名单"])
        rule, original = withdraw.target(state, "new#2")
        self.assertEqual((rule["source"], original), ("new#2", HISTORICAL))

    def test_old_task_record_is_a_valid_request_object(self):
        hook = self.fixture(current=False)
        hook.ask("请整理旧任务记录。\n" + HISTORICAL, "organize")
        self.assert_checks(hook, "schedule-old.txt")
        self.assertEqual([pin["text"] for pin in hook.state()["pins"] if pin["kind"] == "objective"],
                         ["整理旧任务记录"])

    def test_unverified_independent_rule_still_has_a_local_veto(self):
        hook = self.fixture()
        hook.ask("旧任务记录\n" + HISTORICAL, "unverified")
        self.assert_checks(hook, "schedule-current.txt", "schedule-old.txt")
        state = hook.state()
        with self.assertRaises(withdraw.Unavailable):
            withdraw.target(state, "unverified#2")
        self.assert_current_source(hook)

    def test_unclosed_quote_does_not_turn_its_tail_into_a_ban(self):
        hook = self.fixture()
        hook.ask(HEADING + "\n“" + HISTORICAL + "\n" + ADDED, "history")
        self.assert_checks(hook, "schedule-current.txt")
        self.assert_historical_absent(hook)
        self.assert_current_source(hook)

    def test_later_current_section_retains_the_independent_file_ban(self):
        for opening, boundary, source in (
            ("## 旧任务记录", "\n\n## 当前任务的文件限制\n", "history#4"),
            ("### 旧任务记录", "\n\n## 当前任务的文件限制\n", "history#4"),
            (HEADING, "\n当前任务的文件限制：\n", "history#4"),
            (HEADING, "\n\n## 当前任务的文件限制\n", "history#4"),
            (HEADING, "\n\n", "history#3"),
        ):
            with self.subTest(opening=opening, boundary=boundary):
                hook = self.fixture()
                hook.ask(opening + "\n" + HISTORICAL + boundary + ADDED, "history")
                self.assert_checks(hook, "schedule-current.txt", "schedule-added.txt")
                self.assert_historical_absent(hook)
                self.assert_current_source(hook)
                state = hook.state()
                row, = [row for row in context_card.entries(state) if row["source"] == source]
                self.assertEqual(row["text"], ADDED.rstrip("。"))
                with self.assertRaises(withdraw.Unavailable):
                    withdraw.target(state, source)

    def test_subsection_and_continuous_bans_are_still_historical(self):
        for prompt in (
            "## 旧任务记录\n" + HISTORICAL + "\n\n### 当前任务的文件限制\n" + ADDED,
            HEADING + "\n\n" + HISTORICAL + "\n" + ADDED,
            HEADING + "\n" + HISTORICAL + "\n\n当前任务的文件限制\n" + ADDED,
            '## 旧任务记录\n“' + HISTORICAL + "\n\n## 当前任务的文件限制\n" + ADDED,
        ):
            with self.subTest(prompt=prompt):
                hook = self.fixture()
                hook.ask(prompt, "history")
                self.assert_checks(hook, "schedule-current.txt")
                self.assert_historical_absent(hook)
                self.assert_current_source(hook)

    def test_later_current_section_keeps_the_file_condition(self):
        for boundary in ("\n当前任务的文件限制：\n经我确认后\n", "\n经我确认后\n\n"):
            with self.subTest(boundary=boundary):
                hook = self.fixture()
                hook.ask(HEADING + "\n" + HISTORICAL + boundary + ADDED, "history")
                self.assert_checks(hook, "schedule-current.txt")
                self.assert_historical_absent(hook)
                self.assert_current_source(hook)


    def test_blank_line_recovers_a_local_ban_without_opening_the_record(self):
        for archived_switch in ("新任务：整理旧赛果", "「新任务：整理旧赛果」"):
            with self.subTest(archived_switch=archived_switch):
                hook = self.fixture()
                hook.ask(HEADING + "\n" + HISTORICAL + "\n\n" + ADDED + "\n" + archived_switch
                         + "\n\n禁止修改 free.txt。", "history")
                self.assert_checks(hook, "schedule-current.txt", "schedule-added.txt")
                self.assert_historical_absent(hook)
                self.assert_current_source(hook)
                state = hook.state()
                self.assertFalse(state.get("taskSwitches"))
                row, = [row for row in context_card.entries(state) if row["source"] == "history#3"]
                self.assertEqual(row["text"], ADDED.rstrip("。"))
                with self.assertRaises(withdraw.Unavailable):
                    withdraw.target(state, "history#3")

    def test_blank_line_cannot_detach_a_ban_from_its_following_condition(self):
        hook = self.fixture()
        hook.ask(HEADING + "\n" + HISTORICAL + "\n\n" + ADDED + "\n这条文件限制仅在审核期间生效。", "history")
        self.assert_checks(hook, "schedule-current.txt")
        self.assert_current_source(hook)

    def test_consecutive_bans_in_the_same_paragraph_stay_independently_unverified(self):
        for separator in ("\n", ""):
            with self.subTest(separator=separator):
                hook = self.fixture()
                hook.ask(HEADING + "\n" + HISTORICAL + "\n\n" + ADDED + separator + "禁止修改 free.txt。", "history")
                self.assert_checks(hook, "schedule-current.txt", "schedule-added.txt", "free.txt")
                self.assert_historical_absent(hook)
                self.assert_current_source(hook)
                state = hook.state()
                self.assertFalse(state.get("taskSwitches"))
                sources = {"history#3": ADDED.rstrip("。"), "history#4": "禁止修改 free.txt"}
                self.assertEqual({row["source"]: row["text"] for row in context_card.entries(state)
                                  if row["source"].startswith("history#")}, sources)
                for source in sources:
                    with self.assertRaises(withdraw.Unavailable):
                        withdraw.target(state, source)

    def test_a_condition_stays_with_its_ban_among_consecutive_rules(self):
        hook = self.fixture()
        hook.ask(HEADING + "\n" + HISTORICAL + "\n\n" + ADDED
                 + "\n禁止修改 free.txt。\n这条文件限制仅在审核期间生效。", "history")
        self.assert_checks(hook, "schedule-current.txt", "schedule-added.txt")
        self.assert_historical_absent(hook)
        self.assert_current_source(hook)

    def test_read_only_markdown_heading_keeps_its_old_switch_in_the_record(self):
        archive = ("## 旧任务记录（仅供查阅）\r\n" + HISTORICAL
                   + "\r\n\r\n新任务：整理旧赛果\r\n禁止修改 free.txt。")
        for tail, denied in (
            ("", ("schedule-current.txt",)),
            ("\r\n\r\n## 当前任务的文件限制\r\n" + ADDED, ("schedule-current.txt", "schedule-added.txt")),
        ):
            with self.subTest(tail=tail):
                hook = self.fixture()
                hook.ask(archive + tail, "history")
                self.assert_checks(hook, *denied)
                self.assert_historical_absent(hook)
                self.assert_current_source(hook)
                self.assertFalse(hook.state().get("taskSwitches"))

    def test_read_only_words_can_still_name_a_request_object(self):
        hook = self.fixture(current=False)
        hook.ask("请整理旧任务记录（仅供查阅）。\r\n" + ADDED, "organize")
        self.assert_checks(hook, "schedule-added.txt")
        self.assertEqual([pin["text"] for pin in hook.state()["pins"] if pin["kind"] == "objective"],
                         ["整理旧任务记录（仅供查阅）"])

        hook = self.fixture()
        hook.ask("旧任务记录（仅供查阅）\r\n" + ADDED, "neutral")
        self.assert_checks(hook, "schedule-current.txt", "schedule-added.txt")
        with self.assertRaises(withdraw.Unavailable):
            withdraw.target(hook.state(), "neutral#2")


    def test_marked_and_unmarked_title_forms_keep_their_scope(self):
        for prefix, note, colon in product(("", "## "), ("", "（仅供查阅）"), ("", ":", "：")):
            heading = prefix + "旧任务记录" + note + colon
            marked = bool(prefix or colon)
            for newline, embedded in (("\n", False), ("\r\n", True)):
                with self.subTest(heading=heading, newline=newline, embedded=embedded):
                    hook = self.fixture()
                    prompt = newline.join((heading, HISTORICAL))
                    if embedded:
                        prompt += newline * 2 + newline.join(("新任务：整理旧赛果", "禁止修改 free.txt。"))
                    hook.ask(prompt, "history")
                    if marked:
                        self.assert_checks(hook, "schedule-current.txt")
                        self.assert_historical_absent(hook)
                    else:
                        self.assert_checks(hook, "schedule-current.txt", "schedule-old.txt")
                        state = hook.state()
                        row, = [row for row in context_card.entries(state) if row["source"] == "history#2"]
                        self.assertEqual((row["text"], row["sourceStatus"]),
                                         (HISTORICAL.rstrip("。"), "来源待核验"))
                        with self.assertRaises(withdraw.Unavailable):
                            withdraw.target(state, "history#2")
                    self.assert_current_source(hook)
                    self.assertFalse(hook.state().get("taskSwitches"))
