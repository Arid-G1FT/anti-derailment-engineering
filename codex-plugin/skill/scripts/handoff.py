#!/usr/bin/env python3
"""Write a handoff from a self-report and its saved assessment."""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import handoff_integrity
import json
import os
import re
import sqlite3
import sys
import recovery
from itertools import count

from guard import (
    FILE_LIST_LABEL,
    LEVEL_LABEL,
    _utf8_stdio,
    add_evidence_args,
    assessment_path,
    evaluate,
    load_evidence,
    load_report,
    normalize_path,
    read_assessment,
    withdrawn_citation,
)


def items(value) -> list:
    return value if isinstance(value, list) else [value] if value else []


def bullet(values) -> list[str]:
    return [f"- {value}" for value in items(values)] or ["- （无）"]


def check_literal(value: str) -> str:
    # Normalize CommonMark line breaks before indenting the list continuation.
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    if value and value.strip() == value and not re.search(r"[`\t\n]|  ", value):
        return f"`{value}`"
    width = max((len(run) for run in re.findall(r"`+", value)), default=0)
    fence = "`" * max(3, width + 1)
    content = "".join(f"    {line}\n" for line in value.split("\n")) if value else ""
    return f"{fence}text\n{content}    {fence}"


def check_item(value: str, result: str = "") -> str:
    body = check_literal(value)
    if result:
        outcome = check_literal(result)
        if "\n" in body or "\n" in outcome:
            body += f"\n\n    结果：\n\n    {outcome}"
        else:
            body += f" → {outcome}"
    return f"  - {body}"


def sentence_separator(value: str) -> str:
    return " " if value.rstrip().endswith(("。", "！", "？", ".", "!", "?")) else "。"


def render(report: dict, root: str, created: str, verdict: dict | None) -> str:
    result = verdict or {}
    label = LEVEL_LABEL.get(result.get("level"), LEVEL_LABEL["unassessed"])
    pins = result.get("pins") or []
    actual = result.get("actualFiles")
    complete_empty = actual == [] and result.get("evidenceStatus") == "complete"
    reported_files = [entry for entry in items(report.get("files")) if isinstance(entry, dict)]

    out = [
        "# 上下文交接单 / Context handoff",
        "",
        f"- 生成时间：{created}",
        f"- 工作目录：`{os.path.abspath(root)}`",
        f"- 判定：{label}（未经人工抽验）",
        "",
        "## 1. 任务来源与授权边界",
        "",
        f"- 任务来源：{report.get('taskSource') or '未提供'}",
        f"- 目标与完成标准：{report.get('objective') or '未提供'}",
        f"- 报告自述的授权与范围（不是执行许可）：{report.get('authorization') or '未提供'}",
    ]
    for pin in pins:
        label = "关键约束" if pin.get("kind") == "critical" else "固定约束"
        if pin.get("version"):
            label += f" {pin['ruleId']} v{pin['version']}"
        out.append(f"- {label}：{pin['text']}（来源：{pin['source']}）")
    for rule in result.get("naturalFileRules", []):
        out.append(f"- 核对时的用户原话文件限制（来源 {rule['source']}，版本 {rule['version']}）{rule['text']}")
    for rule in result.get("unverifiedFileRules", []):
        out.append(f"- 文件限制来源待核验（{rule['source']}），仍保留预检查：{rule['text']}")
    scope = result.get("constraintState") or {}
    if scope.get("phase"):
        out.append(f"- 当前阶段 {scope['phase']}（依据 {scope['source']}）")
    for rule in scope.get("inactive", []):
        out.append(f"- 非现行约束（{rule['reason']}）{rule['text']}（来源 {rule['source']}）")
    for entry in items(report.get("constraints")):
        if isinstance(entry, dict) and entry.get("text"):
            flag = "" if entry.get("certain", True) else "（不确定）"
            if withdrawn_citation(entry, result.get("withdrawnFileSources", ()), pins):
                flag += "（该来源已撤回，需复核）"
            out.append(f"- 首报所列约束：{entry['text']}（来源：{entry.get('source') or '未提供'}）{flag}")

    out.extend(["", "## 2. 进度盘点", ""])
    for fact in result.get("taskFacts", []):
        kind = {"objective": "目标", "progress": "进度", "decision": "决策"}[fact["kind"]]
        status = "待核对" if fact in result.get("missingTaskFacts", []) else "已匹配"
        if fact in result.get("progressUpdates", []):
            status = "进度更新待核实"
        out.append(f"- 记录的{kind}（{status}，来源 {fact['source']}）{fact['text']}")
    if result.get("reasons"):
        out.extend(bullet(result["reasons"]))
    out.extend(["- 已完成（报告自述）：", *bullet(report.get("done"))])
    out.extend(["- 正在进行（报告自述）：", *bullet(report.get("inProgress"))])
    out.extend(["- 剩余步骤（报告自述）：", *bullet(report.get("remaining"))])
    out.append("- 已做的核对（报告自述，未经核验）：")
    verified = items(report.get("verified"))
    for entry in verified:
        if isinstance(entry, dict):
            command = entry.get("command")
            outcome = entry.get("result")
            out.append(check_item("" if command is None else str(command), "" if outcome is None else str(outcome)))
        else:
            out.append(check_item(str(entry)))
    if not verified:
        out.append("  - （无）")

    out.extend(["", "## 3. 关键决策与依据", ""])
    for entry in items(report.get("decisions")) or ["（无）"]:
        if isinstance(entry, dict):
            decision = entry.get("decision") or "未提供"
            reason = entry.get("reason") or "依据未提供"
            status = "（已否决）" if entry.get("rejected") else ""
            choice = f"{decision}{status}"
            out.append(f"- {choice}{sentence_separator(choice)}{reason}")
        else:
            out.append(f"- {entry}")

    out.extend(["", "## 4. 已改文件清单", ""])
    if "taskFacts" in result:
        out.append("文件清单仅供独立审计，不参与健康判定。")
    result = recovery.split_history(result)
    recovered = result.get("recovery", {})
    layers = {os.path.normcase(row["path"]): row for row in recovered.get("files", [])}
    if recovered:
        out.append("补核来源为当前会话。" if result.get("liveRecovery") else "仅显示保存时的历史快照。")
        if not actual and not complete_empty and recovered == recovery.inventory([], recovered.get("constraints", [])):
            out.append("缺少独立的文件记录，主动回忆无法核验。")
        else:
            out.append(recovery.summary(result) + "。路径证据不证明正文已读，工具返回也不能证明模型保留了内容。")

    def path_source(path):
        row = layers.get(os.path.normcase(path))
        if not row:
            return ""
        label = " " + recovery.LABELS[row["layer"]]
        if row.get("kind") and row.get("ref"):
            label += f"（{row['kind']} · {row['ref']}）"
        if row.get("crossVersion"):
            label += "。跨版本读取，分版核对"
        if previous := row.get("previousRead"):
            label += f"。历史回执 {previous['ref']} 不计入本版"
        if row.get("readPending"):
            return label + "。当前版本待核验，旧回执暂不计入"
        if coverage := row.get("readCoverage"):
            label += f"。最近核对版本 {coverage['version'][:12]}，{coverage['coveredLines']}/{coverage['totalLines']} 行"
        elif row.get("contentRef") or row.get("partialRead"):
            ref = row.get("contentRef") or row["partialRead"]["ref"]
            return label + f"。无版本历史回执 {ref}，当前待核验"
        if row.get("contentRef"):
            return label + f"。单次读全 · 正文回执 {row['contentRef']}"
        if part := row.get("partialRead"):
            ranges = [part, *row.get("otherReads", [])]
            kind = "同版分段读全" if row["contentStatus"] == "cumulative" else "部分读取"
            if coverage and len(coverage["ranges"]) > len(ranges):
                label += "。以下仅列部分回执"
            return label + f"。{kind} " + "、".join(
                f"第 {p['firstLine']}–{p['lastLine']} 行 · {p['ref']}" for p in ranges)
        return label + "。正文不可核验"

    actual_keys = {os.path.normcase(path) for path in actual or []}
    for entry in reported_files:
        path = entry.get("path")
        if not isinstance(path, str):
            continue
        normalized = os.path.normcase(normalize_path(root, path) or "")
        normalized = os.path.normcase(result.get("worktreeAliases", {}).get(normalized, normalized))
        status = "路径已核对" if normalized in actual_keys else "路径未经核验"
        change = str(entry.get("change") or "改动未说明")
        reason = str(entry.get("reason") or "原因未说明")
        out.append(f"- `{path}`。{change}{sentence_separator(change)}{reason}{sentence_separator(reason)}"
                   f"{status}，改动细节为自述。{path_source(normalized)}")
    for path in result.get("missingFiles") or []:
        out.append(f"- `{path}`。会话证据已记录此路径，报告未说明改动与原因。{path_source(path)}")
    if not reported_files and not actual:
        if complete_empty:
            out.append("- 观测范围内没有文件改动记录。")
        else:
            out.append("- 尚不能确定是否改过文件。")

    evidence_label = result.get("evidence", "未提供")
    if evidence_label == "no session evidence":
        evidence_label = "缺少会话文件证据"
    out.extend([
        "",
        "## 5. 数据与状态",
        "",
        f"- 证据来源：{evidence_label}",
        f"- 文件覆盖：{'完整（观测范围内）' if result.get('evidenceStatus') == 'complete' else '部分或不可用'}",
    ])
    file_list_label = FILE_LIST_LABEL.get(result.get("fileListStatus"))
    if file_list_label:
        out.append(f"- {file_list_label}")
    if result.get("evidenceRevision") is not None:
        out.append(f"- 会话证据版本：{result['evidenceRevision']}")
    if result.get("epoch") is not None:
        out.append(f"- 压缩代次：{result['epoch']}")
    if result.get("reportDigest"):
        out.append(f"- 报告摘要：`{result['reportDigest']}`")
    out.extend(bullet(report.get("dataState")))

    out.extend(["", "## 6. 阻塞与现场", ""])
    for field in ("blockers", "lastError", "failedAttempts", "unknowns"):
        values = items(report.get(field))
        if values:
            out.extend(bullet(values))
    if not any(report.get(field) for field in ("blockers", "lastError", "failedAttempts", "unknowns")):
        out.append("- （无）")

    out.extend(["", "## 7. 下一步与验证", "", f"- 下一步：{report.get('nextStep') or '未提供'}"])
    plans = items(report.get("verify"))
    # The entry check describes the whole group. It does not classify
    # individual steps or establish that they ran.
    if result.get("verificationStatus") == "entry-found":
        out.append("- 计划核对（整组入口检查通过，未经执行核验）：")
    else:
        out.append("- 计划核对（未逐项确认可执行入口，未经执行核验）：")
    out.extend(check_item(str(step)) for step in plans)
    if not plans:
        out.append("  - （无）")

    out.extend([
        "",
        "## 新对话开场白",
        "",
        "```text",
        "请先阅读交接单，核对任务来源、授权和当前状态，再从第 7 节继续。",
        "如果交接内容与当前任务书或工作区证据冲突，请指出冲突后继续核对。",
        "```",
        "",
    ])
    return "\n".join(out)


def write_handoff(root: str, out: str | None, markdown: str, date: str) -> str:
    if out:
        path = os.path.abspath(out)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "x", encoding="utf-8", newline="\n") as handle:
            handle.write(markdown)
        return path

    stem = os.path.join(root, f"交接-主执行者-{date}")
    for index in count(1):
        path = f"{stem}{'' if index == 1 else f'-{index}'}.md"
        try:
            with open(path, "x", encoding="utf-8", newline="\n") as handle:
                handle.write(markdown)
            return path
        except FileExistsError:
            with open(path, encoding="utf-8", errors="replace") as handle:
                if handle.read() == markdown:
                    return path


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="Write a context handoff document.")
    parser.add_argument("--root", default=".", help="workspace root (default: cwd)")
    parser.add_argument("--report", default="-", help="JSON report path, or - for stdin")
    parser.add_argument("--assessment", help="override the saved assessment input path")
    parser.add_argument("--out", help="output path (default: 交接-主执行者-YYYY-MM-DD.md)")
    parser.add_argument("--confirmed", action="store_true", help="the user approved writing the handoff")
    parser.add_argument("--json", action="store_true", help="print machine-readable metadata")
    add_evidence_args(parser)
    args = parser.parse_args(argv)

    root = os.path.realpath(args.root)
    try:
        report = load_report(args.report)
        if not isinstance(report, dict):
            raise ValueError("report must be a JSON object")
        live_source = None
        saved = args.assessment or assessment_path(args.report)
        if saved is not None and (args.assessment or os.path.exists(saved)):
            verdict = read_assessment(saved, root, report)
            if args.session:
                from session_state import POLICY_VERSION, check_generation, evidence as session_evidence, load
                state = load(args.session, root, args.state_dir)
                check_generation(state, report)
                check_generation(state, verdict)
                live = recovery.current(state)
                if (not live or not verdict.get("recovery")
                        or any(type(item.get("policyVersion")) is not int or item["policyVersion"] != POLICY_VERSION
                               for item in (state["lastAssessment"], live, verdict))
                        or any(live.get(k) != verdict.get(k) for k in recovery.BINDING)):
                    raise ValueError("no matching current check; omit --session for the saved snapshot only")
                verdict.update(recovery=live["recovery"], liveRecovery=True)
                # Only this previously saved, current, digest-bound ledger
                # result can supply repair context. A fresh evaluation of a
                # bare report against this same session is not such a receipt.
                if (not args.pins and type(live.get("recallRevision")) is int
                        and live["recallRevision"] == verdict.get("recallRevision")):
                    live_source = session_evidence(args.session, root, args.state_dir, read_only=True)
        elif args.session:
            # A task can switch without changing the session ID or epoch.
            # Keep the supplied report and any explicit evidence, not the
            # potentially different current task's private pins or file list.
            from session_state import load
            state = load(args.session, root, args.state_dir)
            manual = argparse.Namespace(**{**vars(args), "session": None})
            evidence = load_evidence(root, manual, include_workspace=False)
            evidence.update(sessionId=state["sessionId"], epoch=state["epoch"],
                            label="未绑定已保存的首报回执；未使用当前任务的记录")
            verdict = evaluate(root, report, evidence)
        else:
            evidence = load_evidence(root, args, include_workspace=False)
            verdict = evaluate(root, report, evidence)
        if not args.confirmed:
            print(
                "ctx-guard: writing a handoff requires user confirmation. "
                "Pass --confirmed after the user explicitly requests or approves writing it.",
                file=sys.stderr,
            )
            return 2
        now = _dt.datetime.now()
        projected, audit = handoff_integrity.inspect(report, verdict, live_source)
        if audit["repairPasses"]:
            # A failed readback/check never triggers a second correction.
            _, final = handoff_integrity.inspect(projected, verdict, live_source)
            if final["findings"] or final["repairPasses"]:
                raise ValueError("handoff projection still conflicts with the recorded source")
        markdown = render(projected, root, now.strftime("%Y-%m-%d %H:%M"), verdict)
        markdown += handoff_integrity.audit_footer(audit)
        out_path = write_handoff(root, args.out, markdown, now.strftime("%Y-%m-%d"))
        expected = markdown.encode("utf-8")
        with open(out_path, "rb") as saved_file:
            if saved_file.read(len(expected) + 1) != expected:
                raise ValueError("saved handoff changed: final version unverified; no further writes")
        audit["savedSha256"] = hashlib.sha256(expected).hexdigest()
    except (ImportError, OSError, RuntimeError, sqlite3.Error, ValueError) as error:
        print(f"ctx-guard: {error}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps({"path": out_path, "level": verdict["level"], "handoffIntegrity": audit}, ensure_ascii=False))
    else:
        print(f"交接单已写入：{out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
