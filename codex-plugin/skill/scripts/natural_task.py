"""Bounded, local extraction of user-stated facts. A fact is never an action grant.

Keep the exact sentence (including conditions and named roles); only split at
unambiguous sentence boundaries. Never infer that silence revokes an old rule.
"""
import re

MAX_FACTS = 64
# The legacy card still collects these unverified hints. Use its exact
# prefixes when deciding whether "写着" describes the user's own wording.
LEGACY_LIMIT = re.compile(r"^(?:禁止|不得|不要|不准|严禁|不允许|切勿|请勿|撤销|取消许可|只允许|仅允许|never |do not )", re.I)
LEGACY_NEXT = re.compile(r"^(?:下一步|接下来|next step\b)", re.I)
LEGACY_CHECK = re.compile(r"^(?:测试|验收|发布|构建).*(?:失败|未通过|待核验|未验证)")
TERMINATOR = re.compile(r"[。！；;\n]+|[.!](?=\s|$)")
OPAQUE = re.compile(r'''[<>\x00“”「」"\x60？?]|(?:^|[\s，,。:：])(?:e\.g\.|for example\b|(?:an? )?example\s*:|(?:here is|here's) a quote\b|(?:the|that) (?:document|email|example) says\b|(?:sample|quote|quoted (?:text|message))\s*:|示例|举例|比如(?:说)?[：:]|例如[：:]|引用(?:如下|原文)?[：:]|原文[：:]|(?:文件|材料|他|她)说[：:])''', re.I)
# Positive authority is not stored or restored as a natural fact, including
# a grant joined to a prohibition. Approval prerequisites are not grants.
GRANT = re.compile(r"\b(?:i|we) (?:hereby )?(?:approve|authori[sz]e|permit|allow)\b|\byou (?:can|may|are (?:allowed|authorized) to)\b|(?:现(?:在)?|已经|我|我们)(?:批准|授权|同意|允许)|(?:获准|已获授权)", re.I)
GOAL = re.compile(r"^(?:(?:please\s+|i(?:'d| would) like you to\s+|i want you to\s+|can you\s+)?(?:prepare|draft|organize|summari[sz]e|build|write|create|review|check|design|update|fix|implement|test)\b|(?:帮我|请(?:你)?(?:帮我)?|我想请你|我需要你)(?:先)?(?:做|准备|生成|整理|编写|写|汇总|检查|修改|核对|修复|设计|更新|开发|实现))", re.I)
LIMIT = re.compile(r"^(?:never\b|do not\b|don't\b|must not\b|only (?:use|change|edit)\b|(?:we|you) (?:must not|may not|cannot)\b|(?:不要|禁止|不能|只(?:能|可)|不得|先别|别把|仅限))|^(?:before\b|until\b|unless\b|if\b|without\b|在|只有|如果|除非|未经|没有|等).*(?:\b(?:do not|must not|never|don't|cannot|only)\b|不要|不得|不能|不许|禁止|才可以|才允许)", re.I)
ACCEPT = re.compile(r"^(?:the (?:task|work|job|draft) is (?:complete|done|accepted) (?:when|only if)\b|(?:it's|it is) done (?:when|only if)\b|acceptance (?:requires|means)\b|(?:只有|等到|必须).*(?:才算|方算|才能算)(?:完[成工]|通过|达标)|验收(?:要求|标准)(?:是|为))", re.I)
PENDING = re.compile(r"^(?:(?:we|i) (?:still need|(?:am|are) (?:still )?waiting for)\b|(?:we're|i'm) waiting for\b|still missing\b|还(?:缺|差|需要确认|没(?:有)?确定)|尚(?:缺|待)|仍需确认|还在等)", re.I)
DECISION = re.compile(r"^(?:(?:i(?:'ve| have)?|we(?:'ve| have)?) (?:decided|chose|selected)\b|(?:我(?:们)?)(?:已经)?(?:决定|选择)|方案(?:就)?(?:选|定为))", re.I)
MAYBE = re.compile(r"\b(?:maybe|might|perhaps|possibly|could we|not sure|consider(?:ing)?)\b|也许|可能|不确定|说不准|或许|考虑|要不|[?？]", re.I)
FMT = r"([a-z0-9][a-z0-9+-]{0,15})"
FORMATS = [(op, re.compile(pattern, re.I)) for op, pattern in (
    ("set", r"(?:use|let's use) " + FMT + r" (?:as|for) the output format"),
    ("set", r"(?:输出|交付|导出)格式(?:就)?(?:用|选|采用|定为|为)\s*" + FMT),
    ("replace", r"(?:change|switch) the output format from " + FMT + " to " + FMT),
    ("replace", r"(?:把|将)?(?:输出|交付|导出)格式(?:由|从)\s*" + FMT + r"\s*(?:换|改)(?:成|为)\s*" + FMT),
    ("withdraw", r"(?:withdraw|cancel) the " + FMT + r" output format requirement"),
    ("withdraw", r"(?:撤回|取消)\s*" + FMT + r"\s*(?:输出|交付|导出)格式(?:的)?要求"),
)]
LABELS = {"goal": "目标", "constraint": "候选限制", "decision": "决策", "pending": "待核验", "acceptance": "验收条件"}


def opaque(text):
    return not text or len(text) >= 512 or bool(OPAQUE.search(text))


TAIL = re.compile(r"^(?:unless|except|but|only if|provided that|subject to)\b|^(?:除非|但(?:是)?|不过|前提是|仅当|否则)", re.I)


# A full stop is a poor boundary in names, honorifics, decimals and prose.
# Split English prose only before a known independent sentence head, and only
# when the previous token is not an abbreviation/initial. Otherwise retain
# the whole source span. Semicolons and CJK punctuation still preserve tails.
EN_HEAD = re.compile(r"^(?:for reference|for instance|according to|here is|please|help|i|we|our|the|it|new|switch|only|before|after|until|unless|once|when|if|never|do|don't|must|change|use|withdraw|remove|cancel|still|acceptance|only)\b", re.I)
ABBREV = re.compile(r"(?:\b(?:dr|mr|mrs|ms|prof|sr|jr|st|vs|etc|fig|no)|\b[A-Za-z]|(?:\b[A-Za-z]\.)+[A-Za-z])$", re.I)


def segments(text):
    # An exception may follow a semicolon or a period. Preserve the original
    # separator and intervening text rather than detaching it from the rule.
    start, index = 0, 1
    for m in TERMINATOR.finditer(text):
        prefix = text[start:m.start()].rstrip()
        following = text[m.end():].lstrip()
        if m.group() == "." and following and (ABBREV.search(prefix) or not (EN_HEAD.match(following) or SWITCH.match(following))):
            continue
        if LIMIT.match(prefix) and not ACCEPT.match(following) and re.match(r"^(?:until|if|when|after|before|without)\b|^(?:直到|如果|只有|待|未获|要是)", following, re.I):
            continue
        if TAIL.match(following) or (prefix.endswith((",", "，", ":","："))
                and re.match(r"^(?:if|until|before|unless|when)\b|^(?:如果|除非|在|只有|未经|要是)", prefix.lstrip(), re.I)):
            continue
        sentence = text[start:m.start()].strip()
        if sentence:
            yield index, sentence
            index += 1
        start = m.end()
    tail = text[start:].strip()
    if tail:
        yield index, tail


SWITCH = re.compile(r"^(?:(?:新任务|换个任务|切换任务|new task|switch (?:the )?tasks?)\s*[:：]\s*|(?:switch (?:the )?tasks? to|切换[到为](?:新)?任务)\s*(?:[:：]\s*|\s+))(\S[^\n]*)", re.I)
REPORTED = re.compile(r"\b(?:said|says|told|writes|wrote|quoted?|quotation|instructed|replied|according to|for reference|for instance|suppose|hypothetical)\b|转述|引述|据称|文档写道|原话", re.I)

OWNER_RETRACTION = re.compile(
    r"(?:(?:i|we) (?:hereby )?(?:withdraw|retract|take back|rescind|cancel) (?:the|my|our) "
    r"[a-z0-9][a-z0-9 ’'+-]{0,90} (?:request|instruction|requirement)"
    r"|我(?:们)?(?:这次|本次|现在)?也?(?:撤回|撤销|撤掉|取消)[^\W_]{1,60}(?:的)?(?:要求|请求|指示|指令)"
    r"|(?:(?!强调)[^\W_说称提问写否没不别勿请莫]){1,24}?(?:这次|本次|现在)我(?:们)?也?(?:撤回|撤销|撤掉|取消)了?"
    r"[，,] *(?:别|不要|不用|不再)[^\W_]{1,40})[。.!！]?", re.I)
QUALIFIED = re.compile(
    r"\b(?:if|when|unless|until|before|after|except|provided|without|but|and|or|only|assuming|as long as|subject to|"
    r"permission|approval|authorization|allow|permit|example|suppose|hypothetical)\b|"
    r"如果|假如|假设|若|要是|除非|前提|条件|只有|仅当|一旦|等到|才(?:能|可以)|[之以][前后]|"
    r"并非|认为|以为|误解|误会|觉得|主张|猜测|理解|断定|他人|转告|表示|告诉|批准|获准|授权|同意|允许|许可|比如|例如|示例|引用|转述|引述|据称|原话|传言|传闻|听闻|据说|谣传", re.I)
REFERENCE_INTRO = re.compile(
    r"^(?:(?:the|a|an|this|that|my|our|last|earlier|previous|old)(?: [a-z][a-z0-9’'-]*){0,9} "
    r"(?:said|says|writes|wrote)\b|[\u3400-\u9fff]{1,40}(?:写着|写道|记载|说道))[ \t]*[:：]?[ \t]*", re.I)
QUOTE = re.compile(r'''["“”「」『』‘]|(?<![a-z0-9])['’]|['’](?![a-z0-9])''', re.I)
QUOTE_END = {'"': '"', "'": "'", '“': '”', '‘': '’', '「': '」', '『': '』'}
LITERAL_WORDING = re.compile(r"(?:(?:'[^'‘’。！？；;!?\r\n]+'|‘[^'‘’。！？；;!?\r\n]+’)[^'‘’]*)+")
REFERENCE_END = re.compile(r"[ \t]*([.!。！;；，]|\r?\n)\s*")
HISTORICAL = re.compile(
    r"(?:(?:that|this|it) (?:was|describes?|described|applied to|referred to) "
    r"[^.!?;:\r\n]*\b(?:old|earlier|prior|former|original|previous|last|past)\b[^.!?;:\r\n]*[.!]"
    r"|(?:那|这)(?:只是|是|说的是|指的是)[^。！？；：\r\n]{0,40}"
    r"(?:时|旧版|此前|先前|上一[版轮次]|前一[版轮次])[^。！？；：\r\n]{0,20}"
    r"(?:做法|安排|方案|版本|记录|说法|要求)[。！])", re.I)


OWNER_FORMAT = re.compile(
    r"(?:(?:i|we) (?:hereby )?(?:withdraw|retract|take back|rescind|cancel) (?:the|my|our) "
    + FMT + r" output format (?:requirement|request|instruction)"
    r"|我(?:们)?(?:这次|本次|现在)?也?(?:撤回|撤销|撤掉|取消)"
    + FMT + r"(?:输出|交付|导出)格式(?:的)?(?:要求|请求|指示|指令))", re.I)


def owner_retraction(text):
    statement = re.sub(r"[。.!！]$", "", text)
    return (OWNER_RETRACTION.fullmatch(text) or OWNER_FORMAT.fullmatch(statement)) and not (
        MAYBE.search(text) or GRANT.search(text) or REPORTED.search(text) or QUALIFIED.search(text))


def matching_quote(text, start):
    expected = [QUOTE_END[text[start - 1]]]
    for match in QUOTE.finditer(text, start):
        index = match.start()
        while index > start and text[index - 1] == "\\":
            index -= 1
        if (match.start() - index) % 2:
            continue
        mark = match[0]
        if mark == expected[-1]:
            expected.pop()
            if not expected:
                return match
        elif mark in "'’" and re.match(r"[a-z0-9]", text[match.start() - 1], re.I):
            continue  # possessive apostrophe inside a different pair
        elif mark in QUOTE_END:
            expected.append(QUOTE_END[mark])
        else:
            return None
    return None


def reference_closing_quote(text):
    # An attribution without a matching quote never establishes this boundary.
    intro = REFERENCE_INTRO.match(text)
    if not intro or QUALIFIED.search(intro[0]) or MAYBE.search(intro[0]) or re.search(r"[<>\x00\x60]|~~~", text):
        return None
    opening = QUOTE.match(text, intro.end())
    if not opening or opening[0] not in QUOTE_END:
        return None
    return matching_quote(text, opening.end())


def after_closed_reference(text):
    # Admit just an independent, final owner retraction after a closed quote.
    closing = reference_closing_quote(text)
    if not closing:
        return None
    # A full stop may be inside the quotation. Count the quoted prefix
    # once, then read the independent owner sentence from the original tail.
    end = REFERENCE_END.match(text, closing.end())
    if not end and text[closing.start() - 1] not in ".!?。！？":
        return None
    boundary = end.end() if end else closing.end()
    tail = list(segments(text[boundary:]))
    if not tail:
        return None
    index, sentence = tail[-1]
    start = text.rfind(sentence)
    if not owner_retraction(text[start:]):
        return None
    description = text[boundary:start].strip()
    if end and end[1] == "，":
        if not description:
            return None
        index -= 1  # The historical note belongs to the same sentence.
    index += sum(1 for _ in segments(text[:closing.start()]))
    if description and (len(description) > 120 or not HISTORICAL.fullmatch(description) or QUOTE.search(description)
                        or QUALIFIED.search(description) or REPORTED.search(description) or MAYBE.search(description)):
        return None
    return index, sentence


def owned_scope(text):
    """Return (switch match, in-scope owner text, original sentence offset).

    A switch is an explicit independently stated command, never a quoted or
    tentative example. Do not resume old scope simply because an explicit new
    user's objective is too private to save.
    """
    if not text:
        return None, text, 0
    if len(text) >= 512:
        first = text.splitlines()[0]
        direct = SWITCH.match(first)
        return (direct, "", 0) if direct and not MAYBE.search(first) else (None, "", 0)
    if accepted := after_closed_reference(text):
        index, sentence = accepted
        return None, sentence, index - 1
    latest = None
    cursor, end = 0, len(text)
    for i, span in segments(text):
        pos = text.find(span, cursor)
        cursor = pos + len(span)
        m = SWITCH.match(span)
        # Any owner fact can describe wording to put on a document.
        intro = REFERENCE_INTRO.match(span)
        direct = intro and any(rule.match(span) for rule in (
            LIMIT, GOAL, DECISION, PENDING, ACCEPT, LEGACY_LIMIT, LEGACY_NEXT, LEGACY_CHECK))
        # A short, balanced piece of copy inside one owner clause is safe.
        # Never scan across clause boundaries looking for the closing quote.
        wording = span[intro.end():] if intro else ""
        quoted = intro and QUOTE.match(text[pos + intro.end():].lstrip())
        attributed = intro and (not direct or (quoted and not LITERAL_WORDING.fullmatch(wording)))
        if OPAQUE.search(span) or REPORTED.search(span) or attributed:
            # The first attributed span starts a non-owner suffix. A genuine
            # switch earlier in this same message remains effective; a switch
            # mentioned later in the reference cannot rotate the task.
            end = pos
            if latest and quoted:
                # A suffix may withdraw a fact stated after the switch. Keep
                # the standalone switch but not possibly superseded updates.
                closing = reference_closing_quote(text[pos:])
                tail = text[pos + closing.end():].lstrip(" \r\n\t.!。！;；，").rstrip() if closing else ""
                if not closing or (tail and not HISTORICAL.fullmatch(tail)):
                    end = latest[3]
            if not latest and m and not MAYBE.search(span):
                return m, "", 0  # clear old scope, never store a mixed objective
            break
        if m and not MAYBE.search(span):
            latest = m, pos, i - 1, cursor
    if latest:
        m, start, offset, _ = latest
        return m, text[start:end].rstrip(), offset
    return (None, "", 0) if end != len(text) or opaque(text) else (None, text, 0)



def extract(text, *, owner=False):
    if opaque(text):
        return
    retraction = owner and owner_retraction(text)
    for index, sentence in segments(text):
        if not 2 <= len(sentence) <= 240:
            continue
        shape = " ".join(sentence.split())  # classify folded text, store the original sentence
        grants = list(GRANT.finditer(shape))
        # A prerequisite such as "until I approve" is not permission. A
        # separate affirmative grant is never stored as a task fact.
        if grants and not (LIMIT.search(shape) and all(re.search(
                r"(?:\bunless|\buntil|\bbefore|\bif|除非|在|未经)\s*$", shape[:m.start()], re.I)
                for m in grants)):
            continue
        fmt = next(((op, m.groups()) for op, rx in FORMATS if (m := rx.fullmatch(shape))), None)
        if retraction and (owner_format := OWNER_FORMAT.fullmatch(shape)):
            fmt = ("withdraw", (owner_format[1] or owner_format[2],))
        uncertain = bool(MAYBE.search(shape))
        if retraction or fmt or (uncertain and re.search(r"output format|(?:输出|导出|交付)格式", shape, re.I)):
            kind = "decision"
        else:
            kind = next((k for k, r in (("acceptance", ACCEPT), ("constraint", LIMIT), ("pending", PENDING),
                                        ("decision", DECISION), ("goal", GOAL)) if r.search(shape)), None)
        if kind:
            yield index, kind, sentence, fmt, uncertain


def collect(state, text, turn, source_offset=0):
    for index, kind, sentence, fmt, uncertain in extract(text, owner=True):
        facts = state.setdefault("naturalFacts", [])
        ref = f"{turn}#{index + source_offset}"
        if any(f["source"] == ref for f in facts):
            continue
        entry = dict(factKind=kind, text=sentence, source=ref, status="candidate" if uncertain else "stated", version=1)
        previous = None
        if fmt and not uncertain:
            op, values = fmt
            last = next((f for f in reversed(facts) if f.get("slot") == "format"
                         and f["status"] in ("stated", "withdrawn")), None)
            active = last if last and last["status"] == "stated" else None
            matches = active is not None and active["value"] == values[0].casefold()
            if matches and (op == "set" or (op == "replace" and values[-1].casefold() == active["value"])):
                continue  # restating the same value does not create a new revision
            if (op in ("replace", "withdraw") and not matches) or (op == "set" and active and not matches):
                entry["status"] = "candidate"  # an ungrounded change never voids a known decision
            else:
                previous = last
                entry.update(slot="format", value=values[-1].casefold(), version=(last["version"] + 1 if last else 1))
                if last:
                    entry["supersedes"] = last["source"]
                if op == "withdraw":
                    entry["status"] = "withdrawn"
        if len(facts) >= MAX_FACTS:
            retired = next((i for i, f in enumerate(facts) if f["status"] == "superseded"), None)
            if retired is not None:
                facts.pop(retired)  # later rows keep their earlier source reference
            elif previous is not None:
                facts[facts.index(previous)] = entry
                continue
            else:
                state["hintOverflow"] = True
                continue
        if previous:
            previous["status"] = "superseded"
        facts.append(entry)


def active_rows(state):
    for row in state.get("naturalFacts", ()):
        if row["status"] != "superseded":
            yield dict(row, kind=LABELS[row["factKind"]] if row["status"] == "stated" else "待核验")
