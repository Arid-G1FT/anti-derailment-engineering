"""Issue #195 source selection through the shipped Codex hook, without owner review."""
import unittest

import test_withdraw
import context_card
import withdraw


GOAL = "目标：整理通知"
ALPHA = "禁止修改 alpha.txt。"
REGISTER = "禁止修改 register.txt。"
AUDIT = "待审核后再发摘要。"
REPORT = "待我确认后再提交报告。"
SUBMIT = "经我确认之后，再提交摘要。"

DELIVERY_CASES = (
    ("plain", (ALPHA, REGISTER), False),
    ("between", (ALPHA, AUDIT, REGISTER), False),
    ("last", (REGISTER, ALPHA, AUDIT), False),
    ("first", (AUDIT, ALPHA, REGISTER), False),
    ("report", (ALPHA, REPORT, REGISTER), False),
    ("inline between", (ALPHA, AUDIT, REGISTER), True),
    ("inline last", (REGISTER, ALPHA, AUDIT), True),
    ("inline first", (AUDIT, ALPHA, REGISTER), True),
    ("inline report", (ALPHA, REPORT, REGISTER), True),
    ("inline punctuated submission", (ALPHA, SUBMIT, REGISTER), True),
)

NON_DELIVERY_CASES = (
    ("file condition after", (REGISTER, ALPHA, "待审核后再发摘要时才生效。")),
    ("file condition before", (REGISTER, "经我确认后", ALPHA)),
    ("incomplete delivery", (REGISTER, ALPHA, "待审核后再发。")),
)


def prompt(parts, inline=False):
    return GOAL + "\n" + ("" if inline else "\n").join(parts)


class DeferredDeliverySource(unittest.TestCase):
    def fixture(self):
        h = test_withdraw.LocalReview()
        h.setUp()
        self.addCleanup(h.doCleanups)
        return h

    def assert_file_checks(self, h, alpha):
        for path, expected in (("alpha.txt", alpha), ("register.txt", "deny"), ("scratch.txt", None)):
            result = h.event("PreToolUse", tool_name="Edit", tool_use_id=path,
                             tool_input={"file_path": path})
            self.assertEqual(result.get("hookSpecificOutput", {}).get("permissionDecision"), expected)
        self.assertFalse(list(h.root.glob("*.txt")))

    def test_separately_bound_delivery_and_file_bans(self):
        for name, parts, inline in DELIVERY_CASES:
            with self.subTest(case=name):
                h = self.fixture()
                h.ask(prompt(parts, inline), "T")
                state = h.state()
                pending = [(f"T#{i}", part.rstrip("。")) for i, part in enumerate(parts, 2)
                           if part in (AUDIT, REPORT, SUBMIT)]
                self.assertEqual([(r["source"], r["text"]) for r in context_card.entries(state)
                                  if r.get("factKind") == "pending"], pending)
                failures = {}
                choices = [(f"T#{i}", part) for i, part in enumerate(parts, 2)
                           if part in (ALPHA, REGISTER)]
                for (source, clause), (other, other_clause) in zip(choices, reversed(choices)):
                    try:
                        display, _ = withdraw.preview(state, h.root, "main", source)
                    except withdraw.Unavailable as refused:
                        failures[source] = str(refused)
                        continue
                    self.assertIn(f"原话「{clause}」", display)
                    self.assertIn(f"{other} · {other_clause.rstrip('。')}", display)
                    for pending_source, value in pending:
                        self.assertIn(f"{pending_source} · {value}", display)
                self.assertEqual(h.state(), state)

                h.event("SessionStart", source="compact")
                self.assert_file_checks(h, "deny")
                compacted = h.state()
                for source, clause in choices:
                    try:
                        row, original = withdraw.target(compacted, source)
                    except withdraw.Unavailable as refused:
                        failures[source] = str(refused)
                        continue
                    self.assertEqual((row["source"], original), (source, clause))
                self.assertEqual(failures, {})

    def test_unmet_conditions_do_not_become_standalone_bans(self):
        for name, parts in NON_DELIVERY_CASES:
            with self.subTest(case=name):
                h = self.fixture()
                h.ask(prompt(parts), "T")
                h.event("SessionStart", source="compact")
                self.assert_file_checks(h, None)
                state = h.state()
                for source in ("T#3", "T#4"):
                    with self.assertRaises(withdraw.Unavailable):
                        withdraw.target(state, source)

    def test_unbound_disputed_or_other_session_sources_are_refused(self):
        case = prompt((ALPHA, AUDIT, REGISTER), inline=True)
        unbound = self.fixture()
        unbound.event("UserPromptSubmit", prompt=case)
        state = unbound.state()
        self.assertFalse(state.get("fileOrigins"))
        for source in ("T#2", "T#4"):
            with self.assertRaises(withdraw.Unavailable):
                withdraw.target(state, source)

        disputed = self.fixture()
        disputed.ask(case, "T", message_version=1)
        disputed.ask(case.replace(AUDIT, REPORT), "T", message_version=2)
        disputed.event("SessionStart", source="compact")
        self.assert_file_checks(disputed, "deny")
        state = disputed.state()
        for source in ("T#2", "T#4"):
            with self.assertRaises(withdraw.Unavailable):
                withdraw.target(state, source)

        current = self.fixture()
        current.ask(case, "T")
        state = current.state()
        for source in ("T#2", "T#4"):
            with self.assertRaises(withdraw.Unavailable):
                withdraw.preview(state, current.root, "different-main", source)
