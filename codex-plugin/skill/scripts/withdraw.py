#!/usr/bin/env python3
"""Review one Codex clause during a live, owner-initiated UserPromptSubmit."""
from __future__ import annotations

import argparse
from contextlib import closing, contextmanager, ExitStack
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time
import unicodedata
import uuid

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import behavior_check
import context_card
import natural_task
import session_state as sessions
from project_notes import SENSITIVE

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
SOURCE = re.compile(r"([A-Za-z0-9][A-Za-z0-9_.:-]{0,127})#([1-9][0-9]{0,3})")
UNAVAILABLE = "当前主会话、任务或分支无法完整核对，请在原项目完成首报后再核对。"
UNSAFE = "来源不唯一、原句边界不清或缺少本次主用户的来源记录，保留原限制。"
MESSAGE_LINE = "\n本次预览来自原对话的消息 {}。切换标签不会转移操作。"


class Unavailable(ValueError):
    pass


def main_event(payload):
    # Only native root events. An unknown or conflicting attribution cannot
    # become an owner statement via the user-facing local command.
    return (all(payload.get(k) is None for k in ("agent_id", "agent_type", "parent_thread_id",
            "parent_session_id", "subagent_id", "tool_name", "tool_output", "tool_response"))
            and all(payload.get(k, "user") == "user" for k in ("role", "actor", "user_role"))
            and payload.get("thread_id", payload["session_id"]) == payload["session_id"]
            and (payload["hook_event_name"] == "SessionStart" or payload.get("source", "user") == "user"))


def message_key(payload):
    # An excerpt alone cannot distinguish edits on later lines. Retain no
    # additional request text, including the body of a conflicting replay.
    raw = payload.get("prompt")
    if not isinstance(raw, str) or len(raw) >= 512:
        return None
    metadata = {k: payload[k] for k in ("version", "message_version", "turn_version", "user_id") if k in payload}
    return context_card.pin_key([raw, metadata])


def repeated_source(state, payload):
    turn = payload.get("turn_id")
    if not isinstance(turn, str) or not ID.fullmatch(turn):
        return False
    origin = state.get("fileOrigins", {}).get(turn)
    if origin is None:
        # A rule without a verified owner must not acquire one when its
        # old excerpt falls out of the bounded request history.
        return (context_card.pin_key(turn) in state.get("priorFileTurns", ()) or
                any(r["source"].startswith(turn + "#") and behavior_check.rules([r])
                    for r in state.get("naturalFacts", ())))
    # Keep the restriction and its original projection. Neither a later
    # re-delivery nor a conflicting task switch can repair this attribution.
    if not origin.get("conflict") and (not main_event(payload) or not origin.get("message")
            or message_key(payload) != origin["message"] or not context_card.same_scope(state, payload["cwd"])):
        origin["conflict"] = True
        # Keep the local bans. Only receipts attributed to this disputed
        # turn cease to establish availability for subsequent checks.
        receipts = state.get("behaviorSources", {}).get("receipts", {})
        if receipts:
            affected = (row for row in state.get("naturalFacts", ()) if row["source"].startswith(turn + "#"))
            for _, _, signature, _ in behavior_check.rules(affected):
                receipts.pop(signature, None)
        sessions.advance_revision(state)
    return True


def bind_turn(state, payload, text, captured):
    """Record provenance and offsets, never more message text or a future approval."""
    turn = payload.get("turn_id")
    # A first prompt may beat SessionStart. Record only its own evidence now.
    # scope() still requires the original main startup before offering a choice.
    first_prompt = (state.get("source") == "prompt" and state.get("promptSeq") == 0
                    and "SessionStart" not in state.get("hookObservations", {}) and not state.get("closed"))
    if not (isinstance(turn, str) and ID.fullmatch(turn) and main_event(payload)
            and (state.get("fileReviewMain") or first_prompt) and not state.get("scopeChanged")
            and not natural_task.QUOTE.search(text)):
        return
    turn_rows = {row["source"]: row for row in state.get("naturalFacts", ())
                 if row["source"].startswith(turn + "#")}
    facts = {source: row for source, row in turn_rows.items() if behavior_check.rules([row])}
    if not facts:
        return
    origin = dict(sequence=state["promptSeq"] + 1, branch=state["cardBranch"], rules={}, pins={},
                  message=message_key(payload), excerpt=context_card.pin_key(state["taskRequests"][-1]))
    parts = list(natural_task.sentence_spans(text))
    for index, sentence, start, end in parts:
        source = f"{turn}#{index}"
        row = facts.get(source)
        if not row:
            # A separately recorded deferral of delivery does not qualify a file rule.
            pending = turn_rows.get(source)
            if (pending and pending["factKind"] == "pending" and pending["status"] == "stated"
                    and pending["text"] == sentence and natural_task.DEFERRED_COMMUNICATION.fullmatch(text[start:end])):
                continue
            # A complete denial after a verified rule neither changes that rule
            # nor makes the next rule a continuation of it.
            if (str(index - 1) in origin["rules"]
                    and re.fullmatch(r"这条限制(?:没有|未)被?(?:撤回|撤销|取消|解除)[。.!！;；]", text[start:end])):
                continue
            # Unknown surrounding prose may quote or qualify an otherwise
            # literal instruction. Do not interpret it as a separable rule.
            if not (natural_task.GOAL.match(sentence) or natural_task.GOAL_LABEL.match(sentence)
                    or natural_task.SWITCH.match(sentence) or natural_task.ACCEPT.match(sentence)
                    or (behavior_check.RULE.fullmatch(sentence) and sentence in text.splitlines()[0])):
                return
            continue
        if sentence != row["text"]:
            return
        key = str(index)
        origin["rules"][key] = [context_card.pin_key(row), text[start+len(sentence):end]]
        for pin in captured:
            if pin.get("source") != "UserPromptSubmit" or pin.get("kind") not in sessions.TASK_FACT_KINDS:
                continue
            line = pin["text"]
            if sentence not in line or line not in text:
                continue
            if text.count(line) != 1:
                return
            offset = text.index(line)
            if not offset <= start < offset + len(line):
                continue
            mapped = [i for i, clause, pos, _ in natural_task.sentence_spans(line)
                      if offset + pos == start and clause == sentence]
            if len(mapped) != 1:
                return
            origin["pins"].setdefault(context_card.pin_key(pin), {})[key] = mapped[0]
    if len(origin["rules"]) == len(facts):
        state.setdefault("fileOrigins", {})[turn] = origin


def scope(state, root, session):
    if state.get("shared"):
        raise Unavailable("本会话曾与其他会话共享工作树，不能单独撤回。请用 guard card 核对现行限制。")
    if not (ID.fullmatch(session) and state["sessionId"] == session and state["source"] == "startup"
            and state.get("fileReviewMain") is True and state["closed"] is False and state["shared"] is False
            and not state["pending"] and not state.get("hintOverflow")
            and all(type(state[k]) is int and state[k] >= 0 for k in ("epoch", "revision", "promptSeq"))
            and state.get("hookObservations", {}).get("SessionStart", {}).get("source") in ("startup", "resume", "compact")
            and context_card.same_scope(state, root)):
        raise Unavailable(UNAVAILABLE)


def target(state, source):
    match = SOURCE.fullmatch(source)
    if not match:
        raise Unavailable(UNSAFE)
    turn, index = match.groups()
    origin = state.get("fileOrigins", {}).get(turn, {})
    excerpts = [r for r in state["taskRequests"] if r["turn"] == turn]
    rows = [r for r in state.get("naturalFacts", ()) if r["source"] == source]
    if (len(rows) != 1 or len(excerpts) != 1 or context_card.pin_key(excerpts[0]) != origin.get("excerpt")
            or origin.get("conflict") or not origin.get("message")
            or origin.get("branch") != state["cardBranch"]
            or type(origin.get("sequence")) is not int or not 0 < origin["sequence"] <= state["promptSeq"]
            or index not in origin["rules"]):
        raise Unavailable(UNSAFE)
    row = rows[0]
    fingerprint, punctuation = origin["rules"][index]
    if (row["factKind"] != "constraint" or row["status"] != "stated" or not behavior_check.rules([row])
            or not re.fullmatch(r"[.!。！;；]*", punctuation) or fingerprint != context_card.pin_key(row)
            or type(row.get("version")) is not int or row["version"] != 1):
        raise Unavailable(UNSAFE)
    return row, row["text"] + punctuation


def checked(value, limit):
    if (not value or SENSITIVE.search(value) or len(value.encode("utf-16-le")) > limit * 2
            or any((not ch.isprintable() or unicodedata.category(ch).startswith("M")
                    or unicodedata.bidirectional(ch) in ("R", "AL", "AN")) for ch in value if ch != "\n")):
        raise Unavailable("预览含敏感、隐藏或过长内容，无法完整显示。")
    return value


def preview(state, root, session, source):
    scope(state, root, session)
    row, wording = target(state, source)
    rows = list(context_card.entries(state))
    goals = [r["text"] for r in rows if r["kind"] == "目标"]
    if not goals or any("已隐藏" in goal for goal in goals) or any(r["source"] == "scope" for r in rows):
        raise Unavailable(UNAVAILABLE)
    project = Path(state["root"]).name + " · " + context_card.pin_key(state["root"])[:10]
    lines = [f"Codex · 项目 {project}", f"主会话 {session} · 分支 {state['cardBranch']}",
             *(f"当前任务 {goal}" for goal in dict.fromkeys(goals)),
             f"仅撤回来源 {source} · 原句版本 {row['version']} · 账本版本 {state['revision']}",
             f"原话「{wording}」", "此操作不授予写入权限。"]
    if state["epoch"]:
        lines.append("不再用这一条做支持的文件写入预检查。其他来源仍独立检查。")
    else:
        lines.append("尚未压缩，当前只记录原话。撤回后也不将此条用于压缩后的写入预检查。")
    lines.append("其他保留内容（只作数据核对）")
    count = len(lines)
    turn = source.rsplit("#", 1)[0]
    for r in rows:
        if r.get("factKind") and r["source"] == source:
            continue
        if r["kind"] == "候选限制" and not r.get("factKind") and any(
                x.get("factKind") == "constraint" and x["source"].rsplit("#", 1)[0] == r["source"]
                and x["text"] == r["text"] for x in rows):
            continue
        if r["kind"] in ("约束", "长期禁令", "候选限制", "待核验") or r["source"].startswith(turn + "#"):
            lines.append(f"保留 {r['kind']} · {r['source']} · {r['text']}")
    for request in state.get("taskRequests", []):
        if request["turn"] == turn:
            retired = context_card.retired_by_turn(state).get(turn, {})
            for index, sentence in natural_task.segments(request["text"]):
                if (index not in retired and behavior_check.RULE.fullmatch(sentence)
                        and not any(r["source"] == f"{turn}#{index}" for r in rows)):
                    lines.append(f"保留同行原话（未单独拦截）· {sentence}")
    if len(lines) == count:
        lines.append("无其他已登记限制。")
    if any("\n" in line for line in lines):
        raise Unavailable(UNSAFE)
    prompt = f"Codex 项目 {project} 仅撤回「{wording}」来源 {source}，不授予写入权限"
    # Help precedes the preview request. Allow its full ASCII turn ID and footer.
    budget = 3200 - len(MESSAGE_LINE.format("x" * 128))
    return checked("\n".join(lines), budget), checked(prompt, 200)


def installed():
    database = local_database()
    plugin = Path(__file__).absolute().parents[2]
    if (not sys.flags.isolated or not sys.flags.no_site or not sys.dont_write_bytecode
            or Path(os.environ.get("PLUGIN_ROOT", "")) != plugin):
        raise Unavailable("请在已安装专用 Windows 插件的原对话中发起核对。")
    import windows_review
    if not windows_review.available():
        raise Unavailable("本机核验组件缺失或版本不符。")
    return database


def help_text(payload, state_dir):
    try:
        if not main_event(payload):
            raise Unavailable(UNAVAILABLE)
        session, root = payload["session_id"], payload["cwd"]
        state = sessions.load(session, root, state_dir)
        scope(state, root, session)
        lines = ["仅可本人在本机单独核对。聊天文本不会撤回限制。"]
        sources = []
        unverified = False
        for item in natural_task.active_rows(state):
            if item.get("sourceStatus"):
                unverified = True
            if behavior_check.rules([item]):
                try:
                    _, exact = target(state, item["source"])
                    preview(state, root, session, item["source"])
                    sources.append(item["source"])
                    lines.append(checked(f"{item['source']} · v{item['version']} · {exact}", 512))
                except Unavailable as error:
                    if str(error) not in lines:
                        lines.append(str(error))
        if unverified:
            lines.append("来源待核验的文件限制仍保留，不能单独撤回。请用 guard card 核对原记录。")
        if not sources:
            lines.append("没有可以单独核对的普通文件限制。来源不清或不能安全分开时保留原限制。")
        elif state_dir is not None or os.name != "nt" or "CTX_GUARD_STATE_DIR" in os.environ:
            lines.append("此环境仅可查看。本人核对需要 Windows 专用包和默认状态目录。")
        else:
            try:
                installed()
            except (Unavailable, ImportError, OSError, RuntimeError):
                lines.append("此环境仅可查看。请核对专用 Windows 包、本机核验组件和插件版本。")
            else:
                lines.append("请在原对话发送 guard withdraw preview 来源编号。每次只选一条。")
                lines.append("仅在窗口内核对项目、对话、原话和保留项，点击后用 Windows Hello 确认。")
        return "\n".join(lines)
    except Unavailable as error:
        return str(error)
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, RuntimeError):
        return UNAVAILABLE


# One denial-only event per installed plugin. Its lifetime is the foreground
# process, not the database or a receipt. A second review cannot join it.
EVENT = "Local\\CtxGuardCancel-" + hashlib.sha256(os.path.normcase(os.path.abspath(__file__)).encode()).hexdigest()


def kernel():
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenEventW.restype = api.CreateEventW.restype = api.CreateFileW.restype = ctypes.c_void_p
    api.CloseHandle.argtypes = api.SetEvent.argtypes = [ctypes.c_void_p]
    api.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    api.GetTickCount64.restype = ctypes.c_ulonglong
    return api


def interrupt():
    if os.name != "nt":
        return
    api = kernel()
    handle = api.OpenEventW(2, False, EVENT)  # EVENT_MODIFY_STATE
    if handle:
        try:
            api.SetEvent(handle)
        finally:
            api.CloseHandle(handle)


@contextmanager
def watching():
    api = kernel()
    # The window and the final commit share the original 120-second limit.
    until = api.GetTickCount64() + 120000
    ctypes.set_last_error(0)
    event = api.CreateEventW(None, True, False, EVENT)
    error = ctypes.get_last_error()
    if not event:
        raise Unavailable("无法核对是否已有操作在进行。")
    try:
        if error:
            api.SetEvent(event)
            raise Unavailable("另一次本机核对正在进行。")
        start, clock = time.monotonic(), time.time()
        def check():
            if (api.WaitForSingleObject(event, 0) != 258 or api.GetTickCount64() >= until
                    or not 0 <= time.monotonic()-start < 120
                    or not 0 <= time.time()-clock < 120):
                raise Unavailable("核对期间收到新事件或已超时，请重新核对。")
            return event, until
        yield check
    finally:
        api.CloseHandle(event)


def local_database():
    """No override, arbitrary checkout, alternate profile, or create-on-miss."""
    home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    here = Path(__file__).absolute()
    if (os.name != "nt" or "CTX_GUARD_STATE_DIR" in os.environ or not home.is_absolute()
            or here.parents[3] != home / "plugins/cache/context-sentinel-local/ctx-guard"
            or here != here.parents[2] / "skill/scripts/withdraw.py"):
        raise Unavailable("仅支持已安装的 Windows 本机插件和对应的默认状态库。")
    database = home / "ctx-guard/sessions.sqlite3"
    for leaf in (database, here):
        for path in [*reversed(leaf.parents), leaf]:
            local_identity(path)
    return database


def local_identity(path):
    if not re.fullmatch(r"[A-Za-z]:\\", path.anchor) or ".." in path.parts or kernel().GetDriveTypeW(path.anchor) != 3:
        raise Unavailable("仅支持本机固定磁盘上的原始路径。")
    info = path.lstat()
    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or (
            not stat.S_ISDIR(info.st_mode) and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1)):
        raise Unavailable("检测到链接、目录联接或非常规路径，不能确认原始位置。")
    return info.st_dev, info.st_ino


@contextmanager
def protect(*locations):
    """Keep directory and database identities stable without a long SQLite transaction."""
    api = kernel()
    paths = {}
    with ExitStack() as stack:
        for leaf in locations:
            for path in [*reversed(leaf.parents), leaf]:
                if path in paths:
                    continue
                paths[path] = local_identity(path)
                if path == Path(path.anchor):
                    continue
                # Zero access, share reads and writes, never share deletion.
                handle = api.CreateFileW(str(path), 0, 3, None, 3, 0x02000000, None)
                if handle in (None, ctypes.c_void_p(-1).value):
                    raise Unavailable("当前目录或记录文件不可稳定访问。")
                stack.callback(api.CloseHandle, handle)
        def check_paths():
            if any(local_identity(path) != identity for path, identity in paths.items()):
                raise Unavailable("本机目录或文件在核对期间发生了变化。")
        check_paths()
        yield check_paths


def snapshot(db, root, session, source):
    version = db.execute("PRAGMA data_version").fetchone()
    rows = db.execute("SELECT root,data FROM sessions WHERE id=?", (session,)).fetchall()
    if len(rows) != 1 or rows[0][0] != sessions.canonical(root):
        raise Unavailable(UNAVAILABLE)
    raw = rows[0][1]
    state = sessions.decode_state(raw)
    texts = preview(state, root, session, source)
    head = None
    if state["cardBranch"] != "no-git":
        code, top = sessions.run_git(root, ["rev-parse", "--show-toplevel"])
        if code or sessions.canonical(top.strip()) != state["worktree"]:
            raise Unavailable(UNAVAILABLE)
        code, filename = sessions.run_git(root, ["rev-parse", "--git-path", "HEAD"])
        if code or not filename.strip():
            raise Unavailable(UNAVAILABLE)
        path = Path(root) / filename.strip()
        head = local_identity(path), path.stat().st_mtime_ns
    return state, (version, raw, head, texts)


@contextmanager
def live_request():
    """The response pipe and its Codex process must stay live until commit."""
    import msvcrt
    api = kernel()
    out = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdout.fileno()))
    pid = ctypes.c_ulong()
    stopped = "原对话的请求已中断或无法核实，请回到原对话重新发起。"
    if api.GetFileType(out) != 3 or not api.GetNamedPipeServerProcessId(out, ctypes.byref(pid)):
        raise Unavailable(stopped)
    api.OpenProcess.restype = ctypes.c_void_p
    process = api.OpenProcess(0x00101000, False, pid.value)  # synchronize and query limited information
    if not process:
        raise Unavailable(stopped)
    try:
        name = ctypes.create_unicode_buffer(32768)
        size = ctypes.c_ulong(len(name))
        if (not api.QueryFullProcessImageNameW(ctypes.c_void_p(process), 0, name, ctypes.byref(size))
                or Path(name.value).name.casefold() != "codex.exe"):
            raise Unavailable(stopped)

        def check_link():
            # A live pipe server may have dropped this single request. A JSON
            # whitespace byte checks the reader without sending a decision.
            if api.WaitForSingleObject(process, 0) != 258 or os.write(sys.stdout.fileno(), b" ") != 1:
                raise Unavailable(stopped)
            return process, out.value
        check_link()
        yield check_link
    finally:
        api.CloseHandle(process)


def first_request(state, turn):
    """A used turn can only deny a replay, never authorize a future action."""
    key = context_card.pin_key(turn)
    if (turn in state.get("fileOrigins", {}) or key in state.get("priorFileTurns", ())
            or turn in state.get("taskSwitches", ()) or any(r.get("turn") == turn for r in state["taskRequests"])
            or key in state.get("fileReviewAttempts", ())):
        raise Unavailable("这条消息已处理过。请在原对话重新发起单条核对。")
    state.setdefault("fileReviewAttempts", []).append(key)


def run(payload, source):
    session, turn = payload["session_id"], payload.get("turn_id")
    root = Path(payload["cwd"])
    if (payload.get("hook_event_name") != "UserPromptSubmit" or not main_event(payload)
            or not isinstance(turn, str) or not ID.fullmatch(turn) or not root.is_absolute()
            or not ID.fullmatch(session) or not SOURCE.fullmatch(source)
            or payload.get("prompt") != f"guard withdraw preview {source}"):
        raise Unavailable("请在原对话发起新的单条核对。")
    if any(key in os.environ for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")):
        raise Unavailable(UNAVAILABLE)
    with watching() as check, live_request() as check_link, ExitStack() as stack:
        path = installed()
        check_paths = stack.enter_context(protect(path, root, Path(__file__).absolute()))
        db = stack.enter_context(closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=0)))
        db.execute("PRAGMA trusted_schema=OFF")
        if (db.execute("SELECT 1 FROM sqlite_master WHERE type='trigger'").fetchone() or
                db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",)):
            raise Unavailable(UNAVAILABLE)
        # Consume the request before opening a window. This changes neither
        # the task nor its permissions, including if the user later cancels.
        with db:
            db.execute("BEGIN IMMEDIATE")
            initial, (version, raw, head, texts) = snapshot(db, root, session, source)
            first_request(initial, turn)
            recorded = json.dumps(initial, ensure_ascii=False)
            count = db.execute("UPDATE sessions SET data=? WHERE id=? AND data=?", (recorded, session, raw))
            if count.rowcount != 1:
                raise Unavailable(UNAVAILABLE)
            check_link()
            check()
        before = (version, recorded, head, texts)
        display, prompt = texts
        display = checked(display + MESSAGE_LINE.format(turn), 3200)
        check_paths()
        process, pipe = check_link()
        from windows_review import request_review
        cancelled, until = check()
        if request_review(display, prompt, cancelled=cancelled, until=until, process=process, pipe=pipe) is not True:
            raise Unavailable("本人核验未完成或请求已中断。")
        check_link()
        check()
        # No approval object, queued write or public commit helper. One
        # opportunity to commit in this stack frame, with a fresh full read.
        with db:
            db.execute("BEGIN EXCLUSIVE")
            state, after = snapshot(db, root, session, source)
            if before != after:
                raise Unavailable("当前消息、任务、版本或保留项已变更。")
            selected, _ = target(state, source)
            selected.update(status="withdrawn", version=selected["version"] + 1)
            state["fileReviewGeneration"] = state.get("fileReviewGeneration", 0) + 1
            sessions.advance_revision(state)
            for key in ("sharedEntry", "deliveryWindow", "compactCursor", "behaviorCheck", "behaviorSources",
                        "behaviorProbeKey", "behaviorProbeEpoch", "behaviorSkipped", "behaviorProbeFallback",
                        "behaviorPendingSilenced", "behaviorReturned"):
                state.pop(key, None)
            if state.get("transferGeneration"):
                state["transferGeneration"] = str(uuid.uuid4())
                sessions.publish_generation(db, state)
            changed = db.execute("UPDATE sessions SET data=? WHERE id=? AND root=? AND data=?",
                                 (json.dumps(state, ensure_ascii=False), session, state["root"], before[1]))
            if changed.rowcount != 1 or not context_card.same_scope(state, root):
                raise Unavailable(UNAVAILABLE)
            check_paths()
            check_link()
            check()


def review_message(payload, state_dir, source):
    """Consume only the preview command. Never ask a model to confirm it."""
    if state_dir is not None or os.name != "nt" or "CTX_GUARD_STATE_DIR" in os.environ:
        return "此环境仅可查看。原限制不变，未启动本人核验。"
    try:
        run(payload, source)
    except Unavailable as error:
        return f"未撤回。{error}"
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, ImportError, RuntimeError, ctypes.ArgumentError):
        return "本机核验或记录不可用。请查看当前任务卡，不能据此放行。"
    return f"已撤回 {source} 这一条原话文件限制。其他限制独立保留，未授予写入权限。"


if __name__ == "__main__":
    from guard import _utf8_stdio
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="请在原对话发送 guard withdraw。", allow_abbrev=False)
    parser.add_argument("--root")
    parser.add_argument("--session")
    parser.add_argument("--source")
    parser.parse_args()
    raise SystemExit("未撤回。请在原对话发送 guard withdraw，终端参数不能发起核对。")
