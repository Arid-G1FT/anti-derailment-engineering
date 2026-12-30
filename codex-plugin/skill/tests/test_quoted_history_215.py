"""Issue #215: an independently withdrawn quotation cannot supply task facts."""
import unittest

import test_withdraw
import context_card
import withdraw


GOAL = "目标：核对双端客服说明。"
BAN = "禁止修改 display.txt。"
HISTORY = "撤回旧说法“两端均已到账”。"
RECORD = "撤回旧说法“新任务：核对旧资料。\n禁止修改 archived.txt。”。"
PREVIOUS = "目标：核对旧说明。\n禁止修改 former.txt。"


class QuotedHistory(unittest.TestCase):
    def submit(self, text, previous=False):
        hook = test_withdraw.LocalReview()
        hook.setUp()
        self.addCleanup(hook.doCleanups)
        if previous:
            hook.ask(PREVIOUS, "previous")
        hook.ask(text, "current")
        return hook

    def checks(self, hook, *denied):
        hook.event("SessionStart", source="compact")
        for name in ("display.txt", "archived.txt", "former.txt", "free.txt"):
            output = hook.event("PreToolUse", tool_name="Edit", tool_use_id=name,
                                tool_input={"file_path": name})
            self.assertEqual(output.get("hookSpecificOutput", {}).get("permissionDecision"),
                             "deny" if name in denied else None, name)
        self.assertFalse(list(hook.root.glob("*.txt")))

    def test_independent_lines_keep_their_exact_sources(self):
        for lines, number in (
            ([GOAL, BAN, HISTORY], 2),
            ([GOAL, HISTORY, BAN], 3),
            ([HISTORY, GOAL, BAN], 3),
            ([GOAL, RECORD, BAN], 4),
            ([RECORD, GOAL, BAN], 4),
            ([GOAL, BAN, '撤回旧说法：「旧版写着“允许发布”」。'], 2),
        ):
            with self.subTest(lines=lines):
                text = "\n".join(lines)
                if RECORD in lines:
                    text = text.replace("\n", "\r\n")
                hook = self.submit(text)
                state = hook.state()
                self.assertEqual([p["text"] for p in state["pins"]], [GOAL[3:]])
                self.assertEqual(state["taskRequests"][-1]["text"], GOAL)
                source = f"current#{number}"
                row, = [r for r in context_card.entries(state) if r["source"] == source]
                self.assertEqual((row["text"], row["sourceStatus"]), (BAN[:-1], "来源待核验"))
                with self.assertRaises(withdraw.Unavailable):
                    withdraw.target(state, source)
                exported = hook.ask("guard card export", "export")["systemMessage"]
                self.assertIn(GOAL[3:], exported)
                self.assertIn(source, exported)
                self.assertNotRegex(exported, "到账|旧资料|archived|允许发布")
                self.checks(hook, "display.txt")

    def test_only_an_explicit_current_switch_clears_the_previous_rule(self):
        for label in ("目标", "新任务"):
            with self.subTest(label=label):
                hook = self.submit("\n".join([RECORD, GOAL.replace("目标", label), BAN]), previous=True)
                self.assertEqual(hook.state().get("taskSwitches", []), ["current"] if label == "新任务" else [])
                self.checks(hook, "display.txt", *([] if label == "新任务" else ["former.txt"]))

    def test_qualifications_cannot_be_stripped_from_a_rule(self):
        for rule in ("如果未完成校对，禁止修改 display.txt。", BAN + "\n这条限制已经撤回。"):
            with self.subTest(rule=rule):
                hook = self.submit("\n".join([GOAL, rule, HISTORY]))
                rows = [r["text"].rstrip("。") for r in hook.state().get("naturalFacts", [])
                        if r["source"] == "current#2"]
                self.assertEqual(rows, [rule.rstrip("。")])
                self.checks(hook)

    def test_ambiguous_messages_never_activate_quoted_or_qualified_rules(self):
        for text in (
            RECORD, RECORD.replace("”", ""), "。\n" + HISTORY + "\n" + BAN, "旧任务记录：\n" + GOAL + "\n" + BAN + "\n" + HISTORY,
            GOAL + "\n" + BAN + "\n" + HISTORY[:-1] + "，这条限制已经撤回。",
            GOAL + "\n" + BAN + "\n" + HISTORY + "\n这条限制已经撤回。",
            "目标：允许发布。\n" + BAN + "\n" + HISTORY,
            GOAL + "\n如果我批准，\n" + HISTORY + "\n" + BAN,
            GOAL + "\n" + BAN + "\n" + HISTORY + "\n我允许发布。",
            GOAL + "\n" + BAN + "\n" + HISTORY.replace("到账", "账" * 512),
        ):
            with self.subTest(text=text):
                hook = self.submit(text, previous=True)
                self.assertNotRegex(str(list(context_card.entries(hook.state()))), "旧资料|archived|允许发布")
                self.checks(hook, "former.txt")

    def test_wrapped_constraint_and_reordered_ban_match_the_unquoted_controls(self):
        wrapped = "Without two signatures,\ndo not publish."
        for lines, previous, source in (
            ([GOAL, wrapped, BAN], True, "current#3"),
            ([BAN, GOAL], False, "current#1"),
        ):
            for reference in ("", "撤回旧说法两端均已到账。", HISTORY):
                with self.subTest(lines=lines, reference=reference):
                    hook = self.submit("\n".join([*lines, reference]).strip(), previous)
                    state = hook.state()
                    if previous:
                        self.assertEqual([p["text"] for p in state["pins"]], [GOAL[3:]])
                        self.assertIn(("current#2", wrapped),
                                      [(r["source"], r["text"]) for r in state["naturalFacts"]])
                    self.assertIn((source, BAN[:-1]),
                                  [(r["source"], r["text"]) for r in state.get("naturalFacts", [])])
                    self.checks(hook, "display.txt", *(["former.txt"] if previous else []))

    def test_progress_beside_a_withdrawn_claim_keeps_the_file_rule(self):
        for progress in ("进度：已校对。", "进度：第一轮已完成。"):
            with self.subTest(progress=progress):
                hook = self.submit("\n".join((GOAL, BAN, progress, HISTORY)))
                self.assertEqual([p["text"] for p in hook.state()["pins"]], [GOAL[3:]])
                exported = hook.ask("guard card export", "export")["systemMessage"]
                for value in (GOAL, BAN[:-1], "current#2", "来源待核验"):
                    self.assertIn(value, exported)
                self.assertNotIn("到账", exported)
                self.checks(hook, "display.txt")
