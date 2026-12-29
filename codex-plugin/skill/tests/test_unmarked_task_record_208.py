"""Issue #208: a bare record label cannot originate a task switch."""
import unittest

import test_withdraw
import context_card
import withdraw


ACTIVE = "禁止修改 active-weather.txt。"
ARCHIVE = "禁止修改 archived-weather.txt。"
NOTES = "禁止修改 archived-notes.txt。"
SWITCH = "新任务：整理旧风向统计表\n禁止修改 archived-summary.txt。"
RECORD = "旧任务记录\n" + ARCHIVE + "\n\n" + NOTES + "\n" + SWITCH


class UnmarkedTaskRecordTests(unittest.TestCase):
    def fixture(self, current=True):
        hook = test_withdraw.LocalReview()
        hook.setUp()
        self.addCleanup(hook.doCleanups)
        if current:
            hook.ask("目标：校勘气象数据表\n" + ACTIVE, "current")
        return hook

    def check_files(self, hook, *denied):
        hook.event("SessionStart", source="compact")
        for path in ("active-weather.txt", "archived-weather.txt", "archived-notes.txt",
                     "archived-summary.txt", "new-weather.txt", "free.txt"):
            check = hook.event("PreToolUse", tool_name="Edit", tool_use_id=path,
                               tool_input={"file_path": path})
            self.assertEqual(check.get("hookSpecificOutput", {}).get("permissionDecision"),
                             "deny" if path in denied else None, path)
        self.assertFalse(list(hook.root.glob("*.txt")))
        return hook.state()

    def check_current(self, state):
        self.assertFalse(state.get("taskSwitches"))
        self.assertEqual([p["text"] for p in state["pins"] if p["kind"] == "objective"], ["校勘气象数据表"])
        rule, original = withdraw.target(state, "current#2")
        self.assertEqual((rule["source"], original), ("current#2", ACTIVE))

    def check_pending(self, state, source, sentence):
        row, = [r for r in context_card.entries(state) if r["source"] == source]
        self.assertEqual((row["text"], row["sourceStatus"]), (sentence.rstrip("。"), "来源待核验"))
        with self.assertRaises(withdraw.Unavailable):
            withdraw.target(state, source)

    def test_embedded_switch_cannot_retire_the_current_task(self):
        for prompt in (RECORD, RECORD.replace("\n\n", "\n").replace("\n", "\r\n")):
            with self.subTest(prompt=prompt):
                hook = self.fixture()
                hook.ask(prompt, "record")
                state = self.check_files(hook, "active-weather.txt", "archived-weather.txt", "archived-notes.txt")
                self.check_current(state)
                self.check_pending(state, "record#2", ARCHIVE)
                self.check_pending(state, "record#3", NOTES)

    def test_no_switch_keeps_only_an_unverified_local_check_for_the_record(self):
        hook = self.fixture()
        hook.ask("旧任务记录\n" + ARCHIVE, "record")
        state = self.check_files(hook, "active-weather.txt", "archived-weather.txt")
        self.check_current(state)
        self.check_pending(state, "record#2", ARCHIVE)

    def test_marked_record_keeps_its_distinct_attribution(self):
        for title in ("旧任务记录：", "## 旧任务记录"):
            with self.subTest(title=title):
                hook = self.fixture()
                hook.ask(title + "\n" + ARCHIVE + "\n" + SWITCH, "record")
                self.check_current(self.check_files(hook, "active-weather.txt"))

    def test_no_owner_goal_is_inferred_from_the_record(self):
        hook = self.fixture(current=False)
        hook.ask("旧任务记录\n" + SWITCH, "record")
        state = self.check_files(hook)
        self.assertFalse(state.get("taskSwitches"))
        self.assertFalse(any(p["kind"] == "objective" for p in state["pins"]))

    def test_later_owner_switch_can_use_the_record_as_its_object(self):
        hook = self.fixture()
        hook.ask(RECORD, "record")
        hook.ask("新任务：整理旧任务记录\n禁止修改 new-weather.txt。", "owner")
        state = self.check_files(hook, "new-weather.txt")
        self.assertEqual(state["taskSwitches"], ["owner"])
        self.assertEqual([p["text"] for p in state["pins"] if p["kind"] == "objective"], ["整理旧任务记录"])
        rule, original = withdraw.target(state, "owner#2")
        self.assertEqual((rule["source"], original), ("owner#2", "禁止修改 new-weather.txt。"))

    def test_prior_owner_switch_and_unverified_positions_are_preserved(self):
        hook = self.fixture()
        hook.ask("新任务：复核降水量\n禁止修改 new-weather.txt。\n" + RECORD, "owner")
        state = self.check_files(hook, "new-weather.txt", "archived-weather.txt", "archived-notes.txt")
        self.assertEqual(state["taskSwitches"], ["owner"])
        self.assertEqual([p["text"] for p in state["pins"] if p["kind"] == "objective"], ["复核降水量"])
        self.check_pending(state, "owner#2", "禁止修改 new-weather.txt。")
        self.check_pending(state, "owner#4", ARCHIVE)
        self.check_pending(state, "owner#5", NOTES)

    def test_a_mention_does_not_block_a_switch(self):
        hook = self.fixture()
        hook.ask("请整理旧任务记录。\n" + SWITCH, "owner")
        state = self.check_files(hook, "archived-summary.txt")
        self.assertEqual(state["taskSwitches"], ["owner"])
        self.assertEqual([p["text"] for p in state["pins"] if p["kind"] == "objective"], ["整理旧风向统计表"])

    def test_bare_read_only_label_retains_the_same_pending_ban_with_or_without_a_switch(self):
        record = "旧任务记录（仅供查阅）\r\n" + ARCHIVE
        for tail in ("", "\r\n\r\n" + SWITCH):
            with self.subTest(tail=tail):
                hook = self.fixture()
                hook.ask(record + tail, "record")
                state = self.check_files(hook, "active-weather.txt", "archived-weather.txt")
                self.check_current(state)
                self.check_pending(state, "record#2", ARCHIVE)
