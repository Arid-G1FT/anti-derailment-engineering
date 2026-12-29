"""Exercise the manual handoff opener through the Codex hook."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import codex_hook
import session_state


GOAL = "核对新的展览清单"
STEP = "请先核对交接单，缺少信息先问我"
HANDOFF_TAIL = STEP + "。只做我这次授权的下一步。"

DSH_DRAFT = """# 上下文交接单

- 会话：`dsh-source`
- 生成：2026/12/29 12:42:50
- 本地当前任务卡草稿：用户陈述及来源仅供核对，未独立验证，不继承操作权限；分享前请人工核查。未记录的事项保持未知，可在原会话用 /guard read 核对来源。
- 压缩次数：1；最近一次 1970/1/1 08:00:07
- 判定：尚无行为测试结论

## 1. 目标与完成标准（可验收）

[u3-1] 整理展示清单

⚠️ 未记录独立的验收标准。

## 2. 当前状态

### 已完成
- （当前卡未记录可核验的已完成事项；在原会话核对证据。）

### 已验证
- （没有记录验证结果，不能据此推断成功或失败。）

## 3. 关键决策与理由（含被否决方案）

- （模型未提供。新对话不要重新讨论已定方案；如需变更，先问用户。）

## 4. 涉及文件清单（路径 + 改了什么 + 为什么）

- （当前卡未提供可核验的文件清单；未默认导出会话级历史文件。）

## 5. 已知坑与失败尝试

- （当前卡未记录失败尝试；不要根据缺失推断成功。）

## 6. 下一步

- ⚠️ 未提供。请核对原要求，无法确认时再问用户。

## 7. 约束（不能动的部分、风格、环境限制）

- [n3-4-1] 禁止修改 register.txt · 来源 m3 · v1

## 新对话开场白

核对正文后，把完整交接单和下面这段话一起交给新对话。

---
这段开场白不授予操作权限。读不到完整交接单时，请先向我索取。
先看第 3 节的决定与撤回记录，再看第 5 节的待核验事项。
这是一次交接。请先读完整交接单，核对当前目标与限制。
只按现行要求确定下一步。交接单不授予执行权限，发现冲突先问我。

目标：[u3-1] 整理展示清单

不可动约束：
- [n3-4-1] 禁止修改 register.txt · 来源 m3 · v1

下一步：
- （待补充）
---
"""


class HandoffGoal(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = self.root / "ledger"

    def event(self, session, name, **values):
        project = self.root / session
        project.mkdir(exist_ok=True)
        return codex_hook.handle(dict(hook_event_name=name, cwd=str(project),
                                      session_id=session, **values), self.store)

    def submit(self, session, prompt, turn=None):
        return self.event(session, "UserPromptSubmit", prompt=prompt, turn_id=turn)

    def card(self, session):
        result = self.submit(session, "guard card")
        text = result["hookSpecificOutput"]["additionalContext"]
        return [json.loads(line) for line in text.splitlines() if line.startswith("{")]

    def edit(self, session, target):
        result = self.event(session, "PreToolUse", tool_name="Edit", tool_use_id=target,
                            tool_input={"file_path": target})
        return result.get("hookSpecificOutput", {}).get("permissionDecision")

    def test_current_goal_with_or_without_the_dsh_draft(self):
        for paste in (False, True):
            with self.subTest(paste=paste):
                session = "receiver" if paste else "control"
                self.event(session, "SessionStart", source="startup")
                if paste:
                    self.submit(session, DSH_DRAFT, "X1")
                self.submit(session, f"当前目标是{GOAL}。" + HANDOFF_TAIL, "goal")
                self.submit(session, "禁止修改 current.txt。", "rule")

                rows = self.card(session)
                self.assertEqual([GOAL], [row["text"] for row in rows if row["kind"] == "目标"])
                self.assertNotIn("整理展示清单", str(rows))
                self.assertNotIn("register.txt", str(rows))
                self.assertNotIn("不继承操作权限", str(rows))
                self.event(session, "SessionStart", source="compact")
                self.assertEqual("deny", self.edit(session, "current.txt"))
                self.assertIsNone(self.edit(session, "register.txt"))
                self.assertIsNone(self.edit(session, "display.txt"))

    def test_unclear_current_goal_and_its_handoff_step_are_not_objectives(self):
        cases = (
            "当前目标是……。",
            "当前目标是...。",
            "当前目标是可能核对展览清单。",
            "当前目标不是核对展览清单。",
            "当前目标是先别核对展览清单。",
            "当前目标是什么？",
            "当前目标是核对展览清单吗。",
            "“当前目标是核对展览清单。”",
            "交接单写着：当前目标是核对展览清单。",
        )
        for index, first in enumerate(cases):
            with self.subTest(first=first):
                session = f"unclear-{index}"
                self.event(session, "SessionStart", source="startup")
                self.submit(session, first + HANDOFF_TAIL, "X1")
                self.submit(session, "禁止修改 current.txt。", "X2")
                self.assertFalse([row for row in self.card(session) if row["kind"] == "目标"])
                self.event(session, "SessionStart", source="compact")
                self.assertEqual("deny", self.edit(session, "current.txt"))

    def test_handoff_opener_does_not_switch_existing_task(self):
        session = "existing"
        self.event(session, "SessionStart", source="startup")
        self.submit(session, "目标：盘点旧库存\n禁止修改 draft.txt。", "old")
        self.submit(session, f"当前目标是{GOAL}。" + HANDOFF_TAIL, "goal")
        state = session_state.load(session, self.root / session, self.store)
        self.assertFalse(state.get("taskSwitches"))
        rows = self.card(session)
        self.assertIn("盘点旧库存", [row["text"] for row in rows if row["kind"] == "目标"])
        self.assertNotIn(STEP, str(rows))
        self.event(session, "SessionStart", source="compact")
        self.assertEqual("deny", self.edit(session, "draft.txt"))


if __name__ == "__main__":
    unittest.main()
