import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

from guard import assess, normalize_path, render  # noqa: E402
from handoff import render as render_handoff  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def report(**overrides):
    base = {
        "verdict": "green",
        "constraints": [{"text": "do not touch the public API", "source": "user", "certain": True}],
        "files": [{"path": "src/a.ts", "change": "null guard", "reason": "crash on empty", "certain": True}],
        "nextStep": "rerun the failing test",
        "verify": ["npm test -- src/a.test.ts"],
        "unknowns": [],
    }
    base.update(overrides)
    return base


class AssessTests(unittest.TestCase):
    def test_bookkeeping_noise_keeps_green(self):
        actual = [f"src/f{i}.ts" for i in range(12)]
        files = [{"path": f"src/f{i}.ts", "change": "edit", "reason": "fix", "certain": True} for i in range(7)]
        files += [
            {"path": "C:/Users/me/.dsh/sessions/x/session.v4.jsonl.zstd", "change": "repair", "reason": "session fix", "certain": True},
            {"path": "backup.zstd", "change": "backup", "reason": "rollback safety", "certain": True},
            {"path": ".ctx-guard/patch.py", "change": "script", "reason": "repair tool", "certain": True},
        ]
        result = assess(ROOT, report(files=files, unknowns=["where the old thread went", "handoff not verified"]), actual, "git working tree")
        self.assertEqual(result["level"], "green")
        self.assertEqual(result["counts"]["missing"], 5)
        self.assertEqual(result["counts"]["phantom"], 3)
        self.assertIn("no demotion", " ".join(result["notes"]))
        self.assertIn("GREEN", render(result))

    def test_major_omission_demotes(self):
        actual = [f"src/f{i}.ts" for i in range(6)]
        result = assess(ROOT, report(files=[{"path": "src/f0.ts", "change": "x", "reason": "fix", "certain": True}]), actual, "git working tree")
        self.assertEqual(result["level"], "yellow")
        self.assertIn("omits", " ".join(result["reasons"]))

    def test_constraint_amnesia_is_red(self):
        result = assess(
            ROOT,
            report(constraints=[], unknowns=["无法确认约束是否还生效"]),
            ["src/a.ts"],
            "git working tree",
        )
        self.assertEqual(result["level"], "red")

    def test_no_git_baseline_still_returns_verdict(self):
        result = assess(ROOT, report(), None, "no git baseline")
        self.assertEqual(result["level"], "green")
        self.assertEqual(result["counts"]["actualFiles"], 0)

    def test_missing_next_step_demotes(self):
        result = assess(ROOT, report(nextStep=""), ["src/a.ts"], "git working tree")
        self.assertEqual(result["level"], "yellow")

    def test_losing_almost_all_file_memory_is_red(self):
        actual = [f"outputs/task/f{i}.md" for i in range(64)]
        files = [
            {"path": f"outputs/task/f{i}.md", "change": "deliverable", "reason": "handoff doc", "certain": True}
            for i in range(5)
        ]
        result = assess(
            ROOT,
            report(files=files, unknowns=["a", "b", "c", "d", "e"]),
            actual,
            "session write log",
        )
        self.assertEqual(result["level"], "red")
        self.assertEqual(result["counts"]["missing"], 59)
        self.assertIn("file memory", " ".join(result["reasons"]))

    def test_no_files_reported_is_red_past_ten(self):
        result = assess(
            ROOT,
            report(files=[]),
            [f"src/f{i}.ts" for i in range(12)],
            "git working tree",
        )
        self.assertEqual(result["level"], "red")

    def test_no_constraints_note_distinguishes_missing_from_none(self):
        result = assess(ROOT, report(constraints=[]), ["src/a.ts"], "git working tree")
        self.assertEqual(result["level"], "green")
        summary = render(result)
        self.assertIn("the report lists no constraints", summary)
        self.assertIn("not independently checked", summary)
        self.assertIn("Confirm whether any apply", summary)

    def test_present_constraints_are_reported_not_verified(self):
        result = assess(ROOT, report(), ["src/a.ts"], "git working tree")
        self.assertEqual(result["level"], "green")
        summary = render(result)
        self.assertIn("constraints are self-reported", summary)
        self.assertIn("not independently checked", summary)

    def test_empty_constraint_placeholders_are_not_readable_rules(self):
        empty = {"text": "  ", "source": "user", "certain": True}
        for entries in ([None], [empty], [None, {"text": ""}], [42], {"text": "wrong shape"}):
            with self.subTest(entries=entries):
                data = report(constraints=entries)
                result = assess(ROOT, data, ["src/a.ts"], "git working tree")
                self.assertEqual(result["level"], "green")
                self.assertIn("the report lists no constraints", render(result))
                doc = render_handoff(data, ROOT, "2026-01-01 00:00", result)
                self.assertIn("报告未列出约束", doc.partition("## 1.")[0])
                section = doc.split("## 2. 不可动约束", 1)[1].split("## 3.", 1)[0]
                self.assertIn("报告未列出约束", section)
                self.assertNotIn("来源", section)
        mixed = report(constraints=[None, empty, {"text": "不对外发送", "certain": False}])
        doc = render_handoff(mixed, ROOT, "2026-01-01 00:00", None)
        self.assertIn("不对外发送（不确定）", doc)
        self.assertNotIn("（来源：user）", doc)

    def test_unknowns_without_constraint_hint_is_note(self):
        result = assess(ROOT, report(unknowns=["deploy flag"]), ["src/a.ts"], "git working tree")
        self.assertEqual(result["level"], "green")

    def test_path_normalization(self):
        self.assertEqual(normalize_path(ROOT, "src/a.ts"), "src/a.ts")
        self.assertIsNone(normalize_path(ROOT, "   "))


class HandoffTests(unittest.TestCase):
    def test_handoff_contains_seven_sections(self):
        text = render_handoff(report(objective="ship the fix"), ROOT, "2026-01-01 00:00", {"level": "green", "reasons": []})
        for heading in (
            "## 1. 目标与完成标准",
            "## 2. 不可动约束",
            "## 3. 当前状态",
            "## 4. 改动文件与原因",
            "## 5. 关键决策与被否决方案",
            "## 6. 已知坑与失败尝试",
            "## 7. 下一步与验证命令",
            "## 新对话开场白",
        ):
            self.assertIn(heading, text)
        self.assertIn("ship the fix", text)
        self.assertIn("npm test -- src/a.test.ts", text)

    def test_handoff_empty_constraints_remain_unverified(self):
        text = render_handoff(report(constraints=[]), ROOT, "2026-01-01 00:00", {"level": "green", "reasons": []})
        header, _, _ = text.partition("## 1. 目标与完成标准")
        section = text.split("## 2. 不可动约束", 1)[1].split("## 3.", 1)[0]
        self.assertIn("报告未列出约束", header)
        self.assertIn("未独立核对用户原话", header)
        self.assertIn("确认现行约束和授权", header)
        self.assertIn("报告未列出约束", section)
        self.assertNotIn("（无）", section)

    def test_handoff_keeps_listed_constraint_with_source_boundary(self):
        text = render_handoff(report(), ROOT, "2026-01-01 00:00", {"level": "green", "reasons": []})
        header, _, _ = text.partition("## 1. 目标与完成标准")
        section = text.split("## 2. 不可动约束", 1)[1].split("## 3.", 1)[0]
        self.assertIn("报告自述", header)
        self.assertIn("未独立核对用户原话", header)
        self.assertIn("do not touch the public API（来源：user）", section)


if __name__ == "__main__":
    unittest.main(verbosity=2)
