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

# Accept a topic-first retraction only for a standalone deliverable name.
# Otherwise a speaker and reporting verb can become part of the "topic".
DELIVERABLE = r"(?:这份|这张|原来的|原有的)?(?:附页|附件|附录|封面|封底|插页|插图|目录|页码|水印|图表|摘要|地图|签收页)"
OWNER_RETRACTION = re.compile(
    r"(?:(?:i|we) (?:hereby )?(?:withdraw|retract|take back|rescind|cancel) (?:the|my|our) "
    r"(?P<item>[a-z0-9][a-z0-9 ’'+-]{0,90}) (?:request|instruction|requirement)"
    r"|我(?:们)?(?:这次|本次|现在)?也?(?:撤回|撤销|撤掉|取消)(?P<object>[^\W_]{1,60}?)(?:的)?(?:要求|请求|指示|指令)"
    + r"|(?P<topic>" + DELIVERABLE + r")(?:这次|本次|现在)我(?:们)?也?(?:撤回|撤销|撤掉|取消)了?"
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
    # Skip a line break after the attribution without shifting source offsets.
    opening = QUOTE.match(text, len(text) - len(text[intro.end():].lstrip()))
    if not opening or opening[0] not in QUOTE_END:
        return None
    return matching_quote(text, opening.end())


# "The cover must read X to count as done" is a criterion on a deliverable.
# A condition attributed to an old record is not a criterion for this task.
WORDING_TEST = re.compile(
    r"^(?:封面|封底|扉页|首页|标题页|海报|卡片|横幅|标签|包装|页眉|页脚)(?:上)?写着"
    r"(?!只有|等到|必须|验收|完成标准)[^，。；！？,;!?\n]{1,60}才算(?:完成|通过)$")


def standalone_pending(text):
    # A short missing item cannot grant an exception to an earlier constraint.
    return (PENDING.match(text) and not re.search(r"[,，;；:：]|\b(?:to|instead|except|but)\b|但是|可以|例外|改为", text, re.I)
            and not any(rule.search(text) for rule in (MAYBE, GRANT, QUALIFIED, REPORTED, OPAQUE, QUOTE)))


def independent_followup(text):
    # Preserve earlier instructions for an independent, unqualified owner
    # statement. This is not permission to import the quoted note or its tail.
    unsafe = (MAYBE, GRANT, REPORTED, OPAQUE, QUOTE)
    description = HISTORICAL.match(text)
    if description:
        if len(description[0]) > 120 or any(rule.search(description[0]) for rule in (*unsafe, QUALIFIED)):
            return False
        text = text[description.end():].lstrip()
        if not text:
            return True
    # A label and exactly one example do not qualify the owner's earlier
    # requirements. Never treat the example itself as a decision.
    example = re.match(r"(?:treat the next sentence as an example|imagine someone saying this)[.!]\s+", text, re.I)
    if example:
        sample = text[example.end():]
        if sample[:1] in QUOTE_END:
            close = matching_quote(sample, 1)
            return bool(close and re.fullmatch(r"[.!。！]?", sample[close.end():].strip()))
        return bool(owner_retraction(sample))
    if any(rule.search(text) for rule in unsafe):
        return False
    parts = list(segments(text))
    for _, sentence in parts:
        # Completion criteria can contain lists and descriptions of evidence.
        # Check for an actual exception or change of authority, not punctuation
        # or nouns such as "approval record" and "exception report".
        if ACCEPT.match(sentence) or re.match(r"^(?:done when\b|验收条件(?:是|为|[:：]))", sentence, re.I):
            if re.search(r"\b(?:unless|except|but|provided that|subject to|no longer|"
                         r"allow(?:s|ed)?|permit(?:s|ted)?|authori[zs](?:e|es|ed)|"
                         r"withdraw(?:s|n)?|revok(?:e|ed)|waiv(?:e|ed)|cancel(?:s|led|ed)?|"
                         r"lift(?:s|ed)? (?:the |this )?(?:ban|restriction))\b|"
                         r"除非|例外|除外|但|前提|授权(?!记录|书|文件)|同意(?!书|记录)|允许|许可(?!证|文件|书|记录)|取消|解除|撤回|撤销|作废|不再|豁免",
                         sentence, re.I):
                return False
            continue
        if re.search(r"[,，;；]|例外|另有|除外|改为|取消|撤回|撤销|作废|解除|可以|忽略|放宽|不再|豁免|"
                     r"\b(?:change|cancel|remove|revoke|drop|replace|lift|instead|exception|withdraw|retract|rescind|ignore|waive|no longer)\b",
                     sentence, re.I):
            return False
        if QUALIFIED.search(sentence) or not (
                GOAL.match(sentence) or LIMIT.match(sentence) or LEGACY_LIMIT.match(sentence)
                or PENDING.match(sentence) or DECISION.match(sentence)
                or re.fullmatch(r"(?:需要|已提供)\[[^\]]{1,48}\][:：].+", sentence)):
            return False
    return bool(parts)


def withdrawn_item(sentence):
    # Format withdrawals go through the versioned slot, including earlier
    # choices in this turn. Only a separate, named item needs filtering.
    if OWNER_FORMAT.fullmatch(sentence):
        return ""
    match = OWNER_RETRACTION.fullmatch(sentence)
    if not match:
        return ""
    item = match["item"] or match["object"] or match["topic"]
    item = re.sub(r"^(?:这份|这张|原来的|原有的)", "", item).casefold()
    # Do not retire "roadmap" when the user withdraws "map".
    return item and re.compile(r"(?<![a-z0-9_])" + re.escape(item) + r"(?![a-z0-9_])")


def withdrawn_request(target, span):
    # Match a request, not every reference to the same noun. An evidence
    # requirement, review result or prohibition is a separate record.
    request = GOAL.match(span)
    if not request:
        return target.fullmatch(span.casefold())
    # A withdrawal names the requested object, not a noun in another
    # deliverable such as "a receipt for the map" or "地图的签收回执".
    obj = re.sub(r"^(?:(?:the|an?|my|our)\s+|这份|这张|一份|一张)", "",
                 span[request.end():].strip().casefold())
    return target.fullmatch(obj)


def direct_check(span, intro):
    # A quoted outcome ("the log says 'failed'") is not a current result.
    # Test only the surrounding text, independent of the verb used to report it.
    if re.search(r"(?:日志|记录|笔记|清单|文档)(?:写着|写道|记载|说道)", intro):
        return False
    result = re.sub(r"'[^']*'|‘[^’]*’", "", span)
    return LEGACY_CHECK.match(result)


def after_closed_reference(text, closing):
    # Only recover a sequence of explicit owner withdrawals and missing
    # items. A qualification anywhere in that sequence invalidates the split.
    end = REFERENCE_END.match(text, closing.end())
    if not end and text[closing.start() - 1] not in ".!?。！？":
        return []
    rest = text[end.end() if end else closing.end():].lstrip()
    description = HISTORICAL.match(rest)
    joined = bool(end and end[1] == "，")
    if joined and not description:
        return []
    if description and (len(description[0]) > 120 or any(rule.search(description[0]) for rule in
                        (QUOTE, QUALIFIED, REPORTED, MAYBE))):
        return []
    offset = sum(1 for _ in segments(text[:closing.start()])) - int(joined)
    if description:
        # segments() can join an unfamiliar example label to a description.
        # Only the matched historical text is safe to skip.
        rest = rest[description.end():].lstrip()
        offset += 1
    rows = []
    for index, sentence in segments(rest):
        if not (owner_retraction(sentence) or standalone_pending(sentence)):
            return []
        rows.append((offset + index, sentence))
    return rows


# A goal label can also mark a boundary inside an unfinished reference.
# It cannot, by itself, authorize a switch or supply a new goal.
GOAL_LABEL = re.compile(r"^(?:目标|本轮目标|任务目标|goal|objective)\s*[:：]\s*\S", re.I)
UNCERTAIN_SWITCH = object()


def owned_scope(text):
    """Return the latest explicit switch and (owner text, original sentence offset) pairs.

    Keep disjoint clauses separate. Reconstructing a string would invent source
    boundaries and can apply a withdrawal to the wrong task.
    """
    if not text:
        return None, []
    if len(text) >= 512:
        first = text.splitlines()[0]
        direct = SWITCH.match(first)
        return (direct if direct and not MAYBE.search(first) else None), []
    latest = None
    cursor, end, extra, withdrawn = 0, len(text), [], []
    for i, span in segments(text):
        pos = text.find(span, cursor)
        cursor = pos + len(span)
        m = SWITCH.match(span)
        intro = REFERENCE_INTRO.match(span)
        # An old log can quote a word such as "failed". It is the introduction,
        # not the outcome in the quotation, that identifies a direct statement.
        direct = intro and (any(rule.match(intro[0]) for rule in (
            LIMIT, GOAL, DECISION, PENDING, LEGACY_LIMIT, LEGACY_NEXT, LEGACY_CHECK))
            or ACCEPT.match(span) or WORDING_TEST.fullmatch(span)
            or direct_check(span, intro[0]))
        wording = span[intro.end():] if intro else ""
        quoted = intro and QUOTE.match(text[pos + intro.end():].lstrip())
        attributed = intro and (not direct or (quoted and not LITERAL_WORDING.fullmatch(wording)))
        if OPAQUE.search(span) or REPORTED.search(span) or attributed:
            if not latest and m and not MAYBE.search(span):
                return m, []  # clear old scope, never store a mixed objective
            end = pos
            reference = text[pos:]
            closing = reference_closing_quote(reference) if quoted else None
            if not latest and intro and not closing:
                # A new task on a later line could be the user's own switch.
                # Neither replay the old scope nor archive it on this evidence.
                for line in reference.splitlines()[1:]:
                    for _, clause in segments(line):
                        boundary = SWITCH.match(clause) or GOAL_LABEL.match(clause)
                        if boundary and not MAYBE.search(clause):
                            return UNCERTAIN_SWITCH, []
            if quoted:
                tail = reference[closing.end():].lstrip(" \r\n\t.!。！;；，").rstrip() if closing else ""
                recovered = after_closed_reference(reference, closing) if tail else []
                if recovered:
                    for index, sentence in recovered:
                        extra.append((sentence, i + index - 2))
                        target = withdrawn_item(sentence)
                        if target:
                            withdrawn.append(target)
                # Unknown qualifications may change any preceding instruction.
                elif not closing or (tail and not independent_followup(tail)):
                    end = latest[3] if latest else 0
            elif not latest and not intro:
                end = 0
            # An unquoted report still has a known start. Validate the
            # owner's complete preceding clauses below, never its body.
            break
        if m and not MAYBE.search(span):
            latest = m, pos, i - 1, cursor
    switch, start, offset, _ = latest or (None, 0, 0, 0)
    prefix = text[start:end].rstrip()
    if opaque(prefix):
        return switch, extra
    if not latest and end < len(text):
        # Only preserve an existing owner update, never unrelated narrative.
        if len(list(extract(prefix, owner=True))) != len(list(segments(prefix))):
            return switch, extra
    if withdrawn:
        # Remove only affected sentences. Retain positions from the original
        # source, even when the withdrawn item is between unrelated facts.
        kept = [(span, offset + index - 1) for index, span in segments(prefix)
                if (switch and index == 1) or not any(withdrawn_request(target, span) for target in withdrawn)]
        return switch, kept + extra
    return switch, [(prefix, offset), *extra]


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
            kind = next((k for k, r in (("acceptance", ACCEPT), ("acceptance", WORDING_TEST), ("constraint", LIMIT), ("pending", PENDING),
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
