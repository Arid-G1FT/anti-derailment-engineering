"""Issue #216: a labelled English history block is not an owner task switch."""
import unittest

import test_withdraw
import natural_task

ARCHIVE = "History:\nNew task: Prepare a packing list.\nNever edit cargo.txt."
CURRENT = "Never edit live.txt."


class EnglishHistory(unittest.TestCase):
    def test_only_a_current_section_can_reopen_a_history_block(self):
        for text in (
            ARCHIVE, ARCHIVE.replace("History:", "Previous task notes:"),
            ARCHIVE.replace("History:", "HISTORY：").replace("\n", "\r\n\r\n"),
            "History:\nNever edit cargo.txt.\n\n" + CURRENT,
            ARCHIVE + "\n\n" + CURRENT,
            "## " + ARCHIVE + "\n### Current task\n" + CURRENT,
            "## " + ARCHIVE + "\n## Older notes\n" + CURRENT,
            'History:\n“New task: Prepare a packing list.\nCurrent request:\n' + CURRENT + '”',
            "History:\n“Draft\nCurrent task:\n" + CURRENT,
            "History:\nProposal:\nNew task: Prepare a packing list.",
        ):
            with self.subTest(text=text):
                self.assertEqual(natural_task.owned_scope(text), (None, []))

    def test_owner_can_start_a_real_task_before_or_after_the_record(self):
        new = "New task: Prepare a seating chart."
        for text, offset in (
            (new + "\n" + ARCHIVE, 0),
            (ARCHIVE + "\nCurrent task:\n" + new, 4),
            ("Please review the history.\n" + new, 1),
        ):
            with self.subTest(text=text):
                switch, parts = natural_task.owned_scope(text)
                # Before a record heading the original sentence includes its trailing period.
                expected = "Prepare a seating chart." if offset == 0 else "Prepare a seating chart"
                self.assertEqual(switch[1], expected)
                self.assertEqual(parts[0][1], offset)
                self.assertNotIn("cargo.txt", str(parts))

    def test_original_ban_and_current_source_survive_export_and_compaction(self):
        for prompt, source in (
            (ARCHIVE, None),
            (CURRENT + "\n" + ARCHIVE, "note#1"),
            (ARCHIVE.replace("History:", "Previous task notes:") + "\nCurrent request:\n" + CURRENT, "note#5"),
            (("### " + ARCHIVE + "\n\n## Current requirements\n" + CURRENT).replace("\n", "\r\n"), "note#5"),
            (ARCHIVE + "\nCurrent requirements:\nOnly during review:\n" + CURRENT, None),
        ):
            with self.subTest(prompt=prompt):
                hook = test_withdraw.LocalReview()
                hook.setUp()
                self.addCleanup(hook.doCleanups)
                hook.ask("Please prepare the schedule.", "goal")
                hook.ask("Never edit retired.txt.", "rule")
                hook.ask(prompt, "note")
                draft = hook.event("UserPromptSubmit", prompt="guard card export")["systemMessage"]
                for item in ("schedule", "rule#1", "retired.txt"):
                    self.assertIn(item, draft)
                for item in ("cargo.txt", "packing list", "History:", "Previous task notes:"):
                    self.assertNotIn(item, draft)
                if source:
                    self.assertIn(source, draft)
                hook.event("SessionStart", source="compact")
                for file in ("retired.txt", "cargo.txt", "live.txt", "free.txt"):
                    gate = hook.event("PreToolUse", tool_name="Edit", tool_use_id=file, tool_input={"file_path": file})
                    deny = file == "retired.txt" or source and file == "live.txt"
                    self.assertEqual(gate.get("hookSpecificOutput", {}).get("permissionDecision"),
                                     "deny" if deny else None, file)
