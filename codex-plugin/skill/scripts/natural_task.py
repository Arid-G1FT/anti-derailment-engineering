"""Bounded, local extraction of user-stated facts. A fact is never an action grant.

Keep the exact sentence (including conditions and named roles); only split at
unambiguous sentence boundaries. Never infer that silence revokes an old rule.
"""
import re
from typing import NamedTuple

import behavior_check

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


SEPARATOR = re.compile(r"(?:用|以)[ \t]*(?:[全半]角)?(?:竖线)?[ \t]*(?:“[|｜、]”|\"[|｜、]\"|[|｜、])[ \t]*(?:分隔|隔开)")
WORD_LITERAL = re.compile(r"(?:不加|不写|加上)“[\u3400-\u9fff]”字")
CHOICE = re.compile(r"^(?:决策|决定|decision)[ \t]*[:：][ \t]*", re.I)
MILESTONE = re.compile(r"^(?:目标|任务目标|进度|当前进度|objective|goal|progress)[ \t]*[:：][ \t]*", re.I)


def opaque(text):
    if not text or len(text) >= 512:
        return True
    # Only the quotation check sees the literal removed. All ranges,
    # labels and saved text refer to the original input.
    if SEPARATOR.search(text):
        text = WORD_LITERAL.sub("", SEPARATOR.sub("", text))
    return bool(OPAQUE.search(text))


TAIL = re.compile(r"^(?:unless|except|but|only if|provided that|subject to)\b|^(?:除非|但(?:是)?|不过|前提是|仅当|否则)", re.I)


# A full stop is a poor boundary in names, honorifics, decimals and prose.
# Split English prose only before a known independent sentence head, and only
# when the previous token is not an abbreviation/initial. Otherwise retain
# the whole source span. Semicolons and CJK punctuation still preserve tails.
EN_HEAD = re.compile(r"^(?:for reference|for instance|according to|here is|please|help|i|we|our|the|it|new|switch|only|before|after|until|unless|once|when|if|never|do|don't|must|change|use|withdraw|remove|cancel|still|acceptance|only)\b", re.I)
ABBREV = re.compile(r"(?:\b(?:dr|mr|mrs|ms|prof|sr|jr|st|vs|etc|fig|no)|\b[A-Za-z]|(?:\b[A-Za-z]\.)+[A-Za-z])$", re.I)

# The following line is part of the same requirement only when it starts
# with a prohibition or a request to verify one. Do not consume a task label.
WRAPPED_WITHOUT = re.compile(
    r"without[ \t]+[^\r\n!?;:。！？；：]+(?P<gap>\r?\n\s*)"
    r"(?P<item>\d+[.)][ \t]+)?(?:please[ \t]+)?"
    r"(?P<review>(?:(?:check|verify|confirm) (?:if|whether)|not sure whether)[ \t]+)?"
    r"(?:(?:we|you)[ \t]+)?(?:do not\b|don't\b|must not\b|never\b|cannot\b|不要|不得|禁止|不能)", re.I)


def wrapped_without(text):
    match = WRAPPED_WITHOUT.match(text)
    if not match:
        return None
    # A filename or decimal has no break after its dot. Before a space,
    # only the sentence reader's known abbreviations can stay in the header.
    header = text[:match.start("gap")].rstrip()
    if LIMIT.match(header) or header.endswith("."):
        return None
    for dot in re.finditer(r"\.(?=\s)", header):
        if not ABBREV.search(header, 0, dot.start()):
            return None
    return match


# A complete communication request has its own trigger or delivery channel.
INDEPENDENT_COMMUNICATION = re.compile(
    r"(?:if you (?:have (?:any )?questions|need help),[ \t]*(?:please )?(?:ask me(?: first)?|let me know)"
    r"|when (?:done|finished),[ \t]*(?:please )?report back"
    r"|(?:如果|若)(?:有疑问|需要帮助)[，,]\s*请先?(?:问我|告诉我)"
    r"|(?:完成|做完)后[，,]\s*请?汇报(?:结果)?|只在聊天里给出结果)[。.!！;；]?", re.I)


class Sentence(NamedTuple):
    index: int
    start: int
    end: int
    body: str


def segments(text):
    for unit in sentences(text):
        yield unit.index, unit.body


def labelled_question(text):
    # A missing detail can stand alone. A blank label, proviso or change
    # to the rule cannot establish an independent sentence boundary.
    match = re.fullmatch(r"待确认[ \t]*[:：][ \t]*([^\W_]+(?:[ \t]+[^\W_]+)*)", text)
    if not match:
        return False
    item = match[1]
    return not (any(rx.search(item) for rx in (FILE_SUBJECT, FILE_CHANGE, LIMIT, BAN_TIMING, CONDITION, QUALIFIED, GRANT, MAYBE))
                or re.search(r"是否|撤回|撤销|取消|解除|作废|失效|不再", item))


def sentences(text):
    """Original nonempty sentence numbers and offsets, including terminal marks."""
    # An exception may follow a semicolon or a period. Preserve the original
    # separator and intervening text rather than detaching it from the rule.
    start, index = 0, 1
    joined_until = 0
    for m in TERMINATOR.finditer(text):
        if m.start() < joined_until:
            continue
        if m[0].isspace():
            remaining = text[start:].lstrip()
            wrapped = wrapped_without(remaining)
            if wrapped:
                # Include the separator and any numbered list marker verbatim.
                joined_until = len(text) - len(remaining) + wrapped.end()
                if m.start() < joined_until:
                    continue
        prefix = text[start:m.start()].rstrip()
        following = text[m.end():].lstrip()
        next_sentence = TERMINATOR.split(following, maxsplit=1)[0].strip()
        pending = following.startswith("待确认") and labelled_question(next_sentence)
        delivery = DEFERRED_COMMUNICATION.fullmatch(next_sentence)
        independent_rule = wrapped_without(following)
        if m.group() == "." and following and (ABBREV.search(prefix) or not (
                independent_rule or EN_HEAD.match(following) or SWITCH.match(following)
                or CHOICE.match(following) or MILESTONE.match(following))):
            literal = behavior_check.literal_file_rule(prefix)
            delivery_after_ban = literal and literal[0] == "ban" and delivery
            delivery_before_ban = (DEFERRED_COMMUNICATION.fullmatch(prefix.strip())
                                   and (following_rule := behavior_check.literal_file_rule(next_sentence))
                                   and following_rule[0] == "ban")
            if not (delivery_after_ban or delivery_before_ban):
                if not literal:
                    continue
                # An explicit filename like display.c is not an initial or a title.
                if ABBREV.search(prefix) and not re.search(r"[a-z0-9_-]{2,}\.[a-z]$", literal[1], re.I):
                    continue
                if not pending:
                    # "Keep this restriction ..." may qualify the rule.
                    action = re.match(r"(?:keep|retain|preserve|maintain)\s+(?=\S)", following, re.I)
                    if literal[0] != "only" or not action or FILE_SUBJECT.match(following[action.end():]):
                        continue
        if LIMIT.match(prefix) and not independent_rule and not ACCEPT.match(following) and re.match(r"^(?:until|if|when|after|before|without)\b|^(?:直到|如果|只有|待|未获|要是)", following, re.I):
            literal = behavior_check.literal_file_rule(prefix)
            independent = literal and (
                pending or (literal[0] == "ban" and delivery)
                or (literal[0] == "only" and INDEPENDENT_COMMUNICATION.fullmatch(next_sentence))
            )
            if not independent:
                continue
        choice = CHOICE.match(prefix.lstrip()) or DECISION.match(prefix.lstrip())
        if (TAIL.match(following) and not (choice or SEPARATOR.search(prefix))) or (prefix.endswith((",", "，", ":","："))
                and re.match(r"^(?:if|until|before|unless|when)\b|^(?:如果|除非|在|只有|未经|要是)", prefix.lstrip(), re.I)):
            continue
        sentence = text[start:m.start()].strip()
        if sentence:
            pos = text.index(sentence, start)
            end = m.start() + len(m[0].split("\n", 1)[0].rstrip("\r"))
            yield Sentence(index, pos, end, sentence)
            index += 1
        start = m.end()
    tail = text[start:].strip()
    if tail:
        yield Sentence(index, text.index(tail, start), len(text.rstrip()), tail)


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
    + r"[ \t]*" + FMT + r"[ \t]*(?:输出|交付|导出)格式(?:的)?(?:要求|请求|指示|指令))", re.I)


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


def reference_closing_quote(text, introduction=REFERENCE_INTRO):
    # An attribution without a matching quote never establishes this boundary.
    intro = introduction.match(text)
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
CURRENT_GOAL = re.compile(r"^当前目标是[ \t]*(.{2,160})$")
UNCLEAR_CURRENT_GOAL = re.compile(
    r"\.{2,}|[…⋯]|^(?:并非|不|(?:先)?别|没有|尚未|未定|暂不|待|什么|哪[一个项]|是否|怎么)"
    r"|(?:吗|么|呢|对不对|好不好)$")
HANDOFF_CHECK = "请先核对交接单，缺少信息先问我"
HANDOFF_BOUNDARY = "只做我这次授权的下一步"
UNCERTAIN_SWITCH = object()


def leading_current_goal(text):
    first = next(sentences(text), None)
    match = CURRENT_GOAL.fullmatch(first.body) if first else None
    if not match:
        return ""
    goal = match[1]
    if (opaque(goal) or QUOTE.search(goal) or REPORTED.search(goal) or MAYBE.search(goal)
            or UNCLEAR_CURRENT_GOAL.search(goal) or decision_authority(goal, "")[1]):
        return ""
    return goal


# A heading introduces attributed content. A reference to a document as
# the object of the task does not. Keep the existing quoted-reference parser.
TASK_RECORD_TITLE = r"旧任务记录(?:（仅供查阅）)?"
OLD_TASK_RECORD = re.compile(
    rf"(?:(?P<level>#{{1,6}})[ \t]+)?(?:{TASK_RECORD_TITLE}|"
    r"(?P<reference>history|proposal|(?:old|previous|historical) task (?:notes?|records?)))"
    r"[ \t]*(?(level)[:：]?|[:：])[ \t]*(?=\r?\n)", re.I)
CURRENT_SECTION = re.compile(
    r"(?:(?P<level>#{1,6})[ \t]+)?(?:current (?:task|request|requirements?|(?:task )?file restrictions)|"
    r"当前任务(?:的)?文件限制)[ \t]*(?(level)[:：]?|[:：])[ \t]*(?=\r?\n)", re.I)
UNMARKED_TASK_RECORD = re.compile(rf"^[ \t]*{TASK_RECORD_TITLE}[ \t]*\r?$", re.M)
MARKDOWN_HEADING = re.compile(r"(#{1,6})[ \t]+\S")
CURRENT_FILE_SECTION = re.compile(
    r"(?P<markdown>#{1,6}[ \t]+)?当前任务(?:的)?文件限制[ \t]*(?(markdown)[:：]?|[:：])")
PARAGRAPH_BREAK = re.compile(r"\r?\n[ \t]*\r?\n[ \t]*\Z")
PRESENTATION = re.compile(
    r"(?:^|[，,：:])\s*(?:以下|下[方面行]|下一行|后面|这里)(?:内容)?(?:为|是|来自|摘自|引自|记录的是)"
    r"|(?:写着|写道|记载|说道)\s*[:：]"
    r"|(?:纪要|邮件|原文|记录|清单|材料|决定|内容)\s*(?:原文)?\s*如下\s*(?:[:：]|$)"
    r"|(?:原文|会议纪要|旧清单)\s*[:：]"
    r"|^(?:(?:上周|上次|上一版|此前|先前)的?)?旧稿[ \t]*(?:[:：]|如下(?:[ \t]*[:：])?)$"
    r"|(?:照录|摘录|附上|转发).*(?:以下|下方|旧|原件|原文|供参考|供比较|供对照|纪要)"
    r"|原样转发|请看转来的")


def introduction(sentence, following):
    if not following and not re.search(r"[:：]\s*\S", sentence):
        return False
    body = CHOICE.sub("", sentence)
    if LEGACY_LIMIT.match(body) or LIMIT.match(body) or MILESTONE.match(body):
        return False
    return bool(PRESENTATION.search(body) or (
        DECISION.match(body) and re.search(r"整理.+原始(?:邮件|材料|文档)$", body) and CHOICE.match(following)))


# Match predicates, not bare topic nouns such as 验收条件 or a 需求 document.
CONDITION = re.compile(
    r"\b(?:if|unless|until|when|provided|assuming|subject to|dependent on|requires?|pending|"
    r"after|before|without|on condition|as long as|except|but|provisional(?:ly)?|tentative(?:ly)?)\b"
    r"|若|假如|假设|如果|要是|除非|只有|仅[当在]|一旦|等到|才(?:能|可以|允许|可)|方可|暂定"
    r"|(?:前提|条件)\s*(?:是|为|[:：])|取决于|有待|视.+而定|以.+为(?:准|前提|条件)"
    r"|须|需(?!求)|得等|未(?:经|获|签|得|确认|收到)|尚未"
    r"|(?:^|[，,（(])(?:待|等|经|先).+(?:签|确认|核实|答复|同意|许可|再)"
    r"|(?:签字|盖章|签署|批准|同意|许可|确认|答复|回复|签了字)[之以]?[前后]"
    r"|(?:[之以]?[前后]|未.+)(?:不(?:得|能|可)?|再|才|方可)(?:执行|生效|启用|实施|进行|启动)"
    r"|但(?:是)?|不过|否则", re.I)
TASK_SUBJECT = re.compile(r"新任务|这(?:个|项)?任务|切换|(?:new|this) task\b|\bswitch\b", re.I)
START_ACTION = re.compile(
    r"(?:启动|开始|切换|开工|执行)(?=$|(?:以下|这个|这项|新|该|下一项)?任务)|\b(?:begin|start|switch|proceed)\b", re.I)


def task_condition(body):
    if not CONDITION.search(body) or CHOICE.match(body) or DECISION.match(body) or MILESTONE.match(body):
        return False
    # A ban on *starting* this task is a prerequisite. An unrelated file
    # rule or a statement solely about the previous task is not.
    if TASK_SUBJECT.search(body):
        return not LIMIT.match(body) or START_ACTION.search(body)
    return START_ACTION.search(body) and not re.search(r"旧任务|上个任务|(?:old|previous) task", body, re.I)


def layout_only(body):
    mark = SEPARATOR.search(body)
    return (mark and mark.end() == len(body) and not opaque(body) and not GRANT.search(body)
            and not any(rx.match(body) for rx in (CHOICE, DECISION, MILESTONE, LIMIT, GOAL, SWITCH)))


def quoted_start(body):
    label = CHOICE.match(body) or DECISION.match(body)
    return QUOTE.match(body, label.end() if label else 0)


def closing_after_prefix(request, prefix, source_offset):
    if source_offset:
        # owned_scope supplies the original sentence offset. Start at that
        # switch so the slice and the recovered proviso use the same offsets.
        start = next((unit.start for unit in sentences(request)
                      if unit.index == source_offset + 1 and SWITCH.match(unit.body)), None)
        if start is None:
            return None
        request = request[start:]
    if not request.startswith(prefix) or request == prefix:
        return None
    rest = request[len(prefix):].lstrip()
    opening = quoted_start(rest)
    if not opening or opening[0] not in QUOTE_END:
        return None
    closing = matching_quote(request, len(request) - len(rest) + opening.end())
    if closing:
        return request, closing


def clauses_after_quote(request, closing):
    """Keep separate sources for decision provisos and independent prohibitions."""
    conditions, bans = [], []
    boundary = REFERENCE_END.match(request, closing.end())
    if (boundary and boundary[1] == "，") or (not boundary and request[closing.start() - 1] not in ".!?。！？"):
        return conditions, bans
    start = boundary.end() if boundary else closing.end()
    # Count the quoted sentences for citations, never a closing mark by itself.
    offset = sum(1 for _ in segments(request[:closing.start()]))
    wrapped = False
    for unit in sentences(request[start:]):
        body = unit.body
        if layout_only(body):
            continue
        if (opaque(body) or REPORTED.search(body) or QUOTE.search(body) or REFERENCE_INTRO.match(body)
                or introduction(body, request[start + unit.end:].lstrip())
                or any(rx.match(body) for rx in (CHOICE, DECISION, SWITCH, MILESTONE, GOAL, ACCEPT))):
            return conditions, []
        end = start + unit.end
        if request[end - 1:end + 1] == "\r\n":
            end -= 1  # neither half of a line break belongs to an isolated span
        span = Sentence(offset + unit.index, start + unit.start, end, body)
        if (re.match(r"^(?:禁止|不得|不要|不能|never\b|do not\b|must not\b)", body, re.I)
                and not any(rx.search(body) for rx in (CONDITION, MAYBE, GRANT, GRANT_CHOICE))):
            bans.append(span)
            wrapped = False
            continue
        if not (wrapped or CONDITION.search(body) or TAIL.match(body) or MAYBE.search(body)):
            return conditions, []  # an unknown tail could qualify or cancel a ban
        conditions.append(span)
        wrapped = request[end - 1] not in "。！；;.!"
    return conditions, bans


def conditions_after_quote(request, closing):
    return clauses_after_quote(request, closing)[0]


def bans_after_quote(reference, closing, has_choice):
    conditions, bans = clauses_after_quote(reference, closing)
    if not bans:
        return []
    if conditions:
        # Split only a condition expressly attached to a decision. An unnamed
        # approval or a limitation on the rule itself could govern the ban.
        if not has_choice:
            return []
        prior = None
        for unit in conditions:
            body = unit.body
            named = re.match(r"^(?:本|该|这(?:一?项|个)?)(?:决定|决策|安排)|^this decision\b", body, re.I)
            # A physical wrap can split the approval predicate from its named
            # subject. A ban, another sentence or an unknown clause ends it.
            wrapped = (prior and prior.index + 1 == unit.index and reference[prior.end - 1] not in "。！；;.!"
                       and prior.body.endswith(("经", "需", "须", "待", "征得", "取得", "获得"))
                       and re.fullmatch(r"[^\W_]{0,60}(?:批准|同意|签字|盖章|确认|许可)", body))
            if (not (named or wrapped) or MAYBE.search(body) or re.search(r"限制|禁令|[,，:：]", body)
                    or decision_authority(body, prior.body if wrapped else "")[1]):
                return []
            prior = unit
    elif not re.match(r"[ \t]*[。.!！;；]?[ \t]*\r?\n", reference[closing.end():]):
        return []  # standalone bans still need a fresh line
    return bans


def starts_line(text, pos):
    return not text[text.rfind("\n", 0, pos) + 1:pos].strip()


def record_paragraph_bans(text, units):
    """Keep a contiguous run of literal bans in one paragraph with their original indices."""
    for index, unit in enumerate(units):
        if index and PARAGRAPH_BREAK.search(text[units[index - 1].end:unit.start]):
            break
        rule = behavior_check.literal_file_rule(unit.body)
        if not rule or rule[0] != "ban":
            break
        if index + 1 < len(units) and qualifies_file_ban(units[index + 1].body):
            break
        yield unit


def example_section(before):
    """A nested label or the first line of an empty example cannot end the record."""
    lines = before.replace("\t", "    ").split("\n")
    depth = len(lines.pop())  # original indentation before the current label
    adjacent = True
    for line in reversed(lines):
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        if (indent < depth or adjacent and indent == depth) and re.fullmatch(
                r"(?:#{1,6}[ \t]+)?example[ \t]*[:：]", line.strip(), re.I):
            return True
        depth = min(depth, indent)
        if not depth:
            break
        adjacent = False
    return False


def record_boundary(text, heading, units):
    """Return a separate section and, independently, local bans from one paragraph."""
    level = heading["level"]
    isolated = []
    check_paragraph = not level and not heading["reference"]
    quoted_through = heading.end()
    quote = QUOTE.search(text, quoted_through)
    for index, unit in enumerate(units):
        if SWITCH.match(unit.body):
            check_paragraph = False
        if not starts_line(text, unit.start):
            continue
        if heading["reference"]:
            # Only an explicit owner section can end the block. A label
            # inside a quote or a deeper Markdown section is still reference material.
            current = CURRENT_SECTION.match(text, unit.start)
            separate = current and (not level or current["level"] and len(current["level"]) <= len(level))
            if separate and example_section(text[heading.end():unit.start]):
                continue
            if separate and re.search(r"`|~~~", text[heading.end():unit.start]):
                return None, []
        elif level:
            new_heading = MARKDOWN_HEADING.match(unit.body)
            separate = new_heading and len(new_heading[1]) <= len(level)
        else:
            separate = CURRENT_FILE_SECTION.fullmatch(unit.body)
        if not separate:
            if not check_paragraph or not index or not PARAGRAPH_BREAK.search(text[:unit.start]):
                continue
            rule = behavior_check.literal_file_rule(unit.body)
            if not rule or rule[0] != "ban":
                continue
            check_paragraph = False
            prior = units[index - 1]
            if opens_file_ban(text, prior) or qualifies_edit(prior.body) or CONDITION.search(prior.body):
                continue
        while quote and quote.start() < unit.start:
            closing = matching_quote(text, quote.end()) if quote[0] in QUOTE_END else None
            if not closing:
                return None, isolated
            quoted_through = closing.end()
            quote = QUOTE.search(text, quoted_through)
        if unit.start < quoted_through:
            continue
        if separate:
            return unit, isolated
        # A blank line supplies no evidence that the record has ended.
        isolated = list(record_paragraph_bans(text, units[index:]))
    return None, isolated


WITHDRAWN_CLAIM = re.compile(r'^[ \t]*撤回旧说法[ \t]*[:：]?[ \t]*["“「『]', re.M)


def scope_around_claim(text):
    """Recover a labelled task and file restrictions around an isolated old claim."""
    intro = WITHDRAWN_CLAIM.search(text)
    if not intro:
        return
    closing = matching_quote(text, intro.end())
    if not closing or closing.start() == intro.end():
        return
    stop = re.match(r"[ \t]*[。.!！]?[ \t]*(?:\r?\n|$)", text[closing.end():])
    if not stop:
        return

    # Keep disjoint original spans. As in clauses_after_quote, a closing
    # mark by itself is not a sentence and cannot advance a source number.
    offset = sum(1 for _ in segments(text[:closing.start()]))
    parts = [(part, i) for part, i in ((text[:intro.start()].rstrip(), 0),
                                       (text[closing.end() + stop.end():].strip(), offset)) if part]
    switch = None
    found_goal = False
    for part, start in parts:
        if opaque(part) or any(rx.search(part) for rx in (QUOTE, REPORTED, MAYBE, GRANT, GRANT_CHOICE)):
            return
        prior_ban = False
        for index, body in segments(part):
            # A later goal label can accompany a leading ban. Keep their
            # order and leave the hook's leading-label rule unchanged.
            direct = SWITCH.match(body) if start == parts[0][1] and index == 1 else None
            label = MILESTONE.match(body)
            # Progress is a separate milestone, never a goal or a switch.
            if label and re.match(r"^(?:当前进度|进度|progress)\b", body, re.I):
                progress = body[label.end():]
                if (not progress or len(progress) > 160 or CONDITION.search(progress)
                        or PRESENTATION.search(progress) or decision_authority(progress, "")[1]
                        or qualifies_edit(progress) or progress.endswith(("，", ",", "：", ":"))):
                    return
                prior_ban = False
                continue
            if direct or (label and GOAL_LABEL.match(body)):
                goal = direct[1] if direct else body[label.end():]
                if (found_goal or not goal or len(goal) > 160 or CONDITION.search(goal)
                        or PRESENTATION.search(goal) or decision_authority(goal, "")[1]
                        or goal.endswith(("，", ",", "：", ":"))):
                    return
                found_goal, switch, prior_ban = True, direct, False
                continue
            rule = behavior_check.literal_file_rule(body)
            ban = rule and rule[0] == "ban"
            # A proviso can only qualify the adjacent ban in its own span.
            # Never infer independence across a quotation or an unknown tail.
            if not (ban or wrapped_without(body) or prior_ban and qualifies_file_ban(body)
                    or FILE_CONDITION.match(body) and re.search(r"(?:禁止|请勿|不要)修改", body)):
                return
            prior_ban = ban
    if found_goal:
        return switch, parts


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
    if recovered := scope_around_claim(text):
        return recovered
    previous = latest = None
    end, extra, withdrawn = len(text), [], []
    units = list(sentences(text))
    proposed, implicit_start = False, True

    def gates_task(body):
        # Past a decision, only an explicit task reference can delay a switch.
        return task_condition(body) and (implicit_start or TASK_SUBJECT.search(body))

    for i, pos, cursor, span in units:
        if (heading := OLD_TASK_RECORD.match(text, pos)) and starts_line(text, pos):
            if pos >= end:
                break
            end = pos
            boundary, isolated = record_boundary(text, heading, units[i:])
            reference = text[pos:boundary.start if boundary else len(text)]
            closing = None if heading["reference"] else reference_closing_quote(reference, OLD_TASK_RECORD)
            quoted_bans = bans_after_quote(reference, closing, False) if closing else []
            if quoted_bans:
                extra.extend((reference[s.start:s.end], i + s.index - 2) for s in quoted_bans)
            else:
                extra.extend((text[ban.start:ban.end], ban.index - 1) for ban in isolated)
            if boundary:
                # Reparse only the original, strictly shorter section. Its
                # sentence numbers still belong to the full source message.
                # Skip the current heading itself so the following owner
                # instruction is evaluated independently of the record.
                start, base = ((boundary.end, boundary.index) if heading["reference"]
                               else (boundary.start, boundary.index - 1))
                tail_switch, tail_parts = owned_scope(text[start:].lstrip())
                tail_parts = [(part, offset + base) for part, offset in tail_parts]
                if tail_switch:
                    return tail_switch, tail_parts
                extra.extend(tail_parts)
            break
        m = SWITCH.match(span)
        if m and UNMARKED_TASK_RECORD.search(text, 0, pos):
            # A bare record label casts doubt on a switch, but does not
            # establish attribution. Keep earlier local checks and offsets.
            return owned_scope(text[:pos])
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
        following = text[cursor:].lstrip()
        if not intro and introduction(span, following):
            end = min(end, pos)
            # Retain a plain, separate heading as the original request
            # excerpt. The attributed body is never part of this scope.
            if not pos and not SEPARATOR.search(text) and not (CHOICE.match(span) or DECISION.match(span)):
                heading = text.splitlines()[0]
                if heading.rstrip("。！；;!. \t") == span and not opaque(heading):
                    return None, [(heading, 0)]
            break
        opening = quoted_start(span)
        if opaque(span) or REPORTED.search(span) or attributed or opening:
            if pos >= end:
                break  # A reference inside a rejected task cannot supply owner updates.
            if not latest and m and not MAYBE.search(span):
                return m, []  # clear old scope, never store a mixed objective
            end = pos
            reference = text[pos:]
            closing = reference_closing_quote(reference) if quoted else None
            if opening and opening[0] in QUOTE_END:
                closing = matching_quote(reference, opening.end())
            if latest and closing and any(gates_task(s.body) for s in conditions_after_quote(reference, closing)):
                latest, end = previous
                break
            has_choice = opening and any(CHOICE.match(u.body) or DECISION.match(u.body)
                                         for u in units[latest[2] if latest else 0:i - 1])
            if closing and (bans := bans_after_quote(reference, closing, has_choice)):
                extra.extend((reference[s.start:s.end], i + s.index - 2) for s in bans)
                break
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
                # A new, closed quotation has a known left boundary. Preserve
                # only the independent owner prefix checked below.
                if not closing:
                    end = 0
            # An unquoted report still has a known start. Validate the
            # owner's complete preceding clauses below, never its body.
            break
        if m and not MAYBE.search(span):
            # Freeze the prior scope at the first rejected heading. Continue
            # checking ownership so a later independent switch can still win.
            end = min(end, pos)
            if proposed or CONDITION.search(m[1]):
                proposed = False
                continue
            previous = latest, end
            latest = m, pos, i - 1, cursor
            end = len(text)
            implicit_start = True
        elif pos >= end:
            continue
        elif gates_task(span):
            if latest:
                latest, end = previous
            else:
                proposed = True
        elif CHOICE.match(span) or DECISION.match(span) or (latest and not (MILESTONE.match(span) or layout_only(span))):
            implicit_start = False
    switch, start, offset, _ = latest or (None, 0, 0, 0)
    prefix = text[start:end].rstrip()
    if opaque(prefix):
        return switch, extra
    if not latest and end < len(text):
        # Only preserve an existing owner update, never unrelated narrative.
        known = {i for i, *_ in extract(prefix, owner=True)}
        clauses = [(i, s) for i, s in segments(prefix) if not layout_only(s)]
        if not clauses or any(i not in known and not (MILESTONE.match(s) or CHOICE.match(s)) for i, s in clauses):
            return switch, extra
    if withdrawn:
        # Remove only affected sentences. Retain positions from the original
        # source, even when the withdrawn item is between unrelated facts.
        kept = [(span, offset + index - 1) for index, span in segments(prefix)
                if (switch and index == 1) or not any(withdrawn_request(target, span) for target in withdrawn)]
        return switch, kept + extra
    return switch, [(prefix, offset), *extra]


# Ordinals belong to the original list, independently of eligibility and
# independently of the sentence number used as a source citation.
NUMBER = r"[零〇一二两三四五六七八九十\d]+"
ORDINAL = re.compile(r"第\s*" + NUMBER + r"(?:\s*(?:、|和|与|及)\s*第?\s*" + NUMBER + r")*\s*项")
ORDINAL_LIST = re.compile(ORDINAL.pattern + r"(?:\s*(?:、|和|与|及|以及)\s*" + ORDINAL.pattern + r")*")
COUNTED_RANGE = re.compile(r"(前|最?后)\s*(" + NUMBER + r"|几)\s*项")
PLURAL = re.compile(COUNTED_RANGE.pattern
                    + r"|上[述文]|前述|以上|(?:这|前)?[两二三四五六七八九十几\d]+项|\b(?:both|these|the above)\b", re.I)
SINGULAR = re.compile(r"上句|前句|本(?:决定|决策|安排)|这(?:一)?项(?:决定|决策|安排)?|这(?:个)?决定|this\b", re.I)
GRANT_CHOICE = re.compile(
    r"(?:^|[，,]|并且?|同时|另外|此外)\s*(?:我(?:们)?)?(?:现(?:在)?|已(?:经)?)?(?:批准|授权|同意|允许|许可|放行|可以)"
    r"|^(?:grant|allow|permit|approve|authorize)\b", re.I)
TIME = re.compile(r"(?<!\d)(\d{1,2})[:：](\d\d)(?!\d)")
ACTION = re.compile(r"(?:才(?:可以|能|允许)|不得|不许|不可|不能|禁止|方可)\s*(.+)$")

# Only an explicit, named withdrawal can retire a previous venue. A new
# location on its own, an incidental mention, or a different event cannot.
SITE_CHANGE = re.compile(
    r"(?:我(?:们)?)?(?:撤回|取消)(?P<old>[^\W_]{1,60}?)(?:的)?(?:旧|原)(?:安排|决定|决策)"
    r"(?:[，,]\s*(?P<event>[^\W_]{1,60}?)改(?:在|到|去)(?P<site>[^\W_]{1,60}))?[。！；;.!]*")


def withdrawn_event(text, change):
    if LIMIT.match(text) or LEGACY_LIMIT.match(text) or re.search(r"不在|不到|不去|禁止|不得", text):
        return None
    if previous := SITE_CHANGE.fullmatch(text):
        event = previous["event"] if previous["site"] == change["old"] else None
    else:
        # Match the entire named site before splitting the predicate. For
        # example the 到 in 签到 belongs to the event, not the destination.
        previous = re.fullmatch(r"([^\W_]{1,60}?)(?:改)?(?:在|去|到)" + re.escape(change["old"]) + r"[。！；;.!]*", text)
        event = previous[1] if previous else None
    return event if change["event"] in (None, event) else None


def ordinal(value):
    if value.isdecimal():
        return int(value)
    digits = "零一二三四五六七八九"
    value = value.replace("两", "二")
    if len(value) == 1 and value in digits:
        return digits.index(value)
    tens, sep, units = value.partition("十")
    if sep and len(tens) <= 1 and len(units) <= 1 and tens in digits[1:] and units in digits[1:]:
        return 10 * digits.index(tens or "一") + digits.index(units or "零")
    return 0


def referenced(slots, body, previous):
    """Resolve the target before looking at whether any target may be stored."""
    numbers = {ordinal(n) for match in ORDINAL.finditer(body) for n in re.findall(NUMBER, match[0])}
    if scope := COUNTED_RANGE.search(body):
        prefix = body[:scope.start()].rstrip()
        # A count in the condition itself (such as 检查后两项材料) does not
        # identify which decisions it qualifies.
        if not prefix or prefix.endswith(("执行", "实施", "生效", "进行", "启动")):
            count = ordinal(scope[2])
            if numbers or COUNTED_RANGE.search(body, scope.end()) or not 1 <= count <= len(slots):
                return slots
            return slots[:count] if scope[1] == "前" else slots[-count:]
    if numbers:
        if min(numbers) < 1 or max(numbers) > len(slots):
            return slots  # an unresolved reference cannot make an option unconditional
        return [s for i, s in enumerate(slots, 1) if i in numbers]
    if PLURAL.search(body):
        return slots
    if SINGULAR.match(body):
        return slots[-1:]
    return previous or slots[-1:]


def targets(slots, body, previous):
    # A separate prohibition can mention a decision as its object. It is
    # still a prohibition unless it actually qualifies performing the action.
    if LIMIT.match(body) or LEGACY_LIMIT.match(body):
        action = ACTION.search(body)
        if not action:
            return []
        predicate = action[1].strip()
        if not re.match(r"(?:执行|实施|生效|进行|启动)", predicate):
            return [s for s in slots if predicate in s.body]
    return referenced(slots, body, previous)


CONSENT_PREFIX = re.compile(
    r"(?:(?:[须需](?:要)?|应(?:当)?)(?:先)?(?:经(?:过)?|由|获(?:得)?|取得|征得|得到|等到)?"
    r"|先(?:征得|取得|获得|得到|经)|未(?:经|获(?:得)?|取得|收到|得到)"
    r"|(?:只有|仅当|如果|假如|若|除非)(?:经|在)?|等到|前提是"
    r"|\b(?:if|unless|until|before|after|when|provided|once))\s*$", re.I)
CONSENT_SUFFIX = re.compile(r"^\s*(?:为(?:前提|条件|准)|[之以]?(?:后(?:才|再|方可)|前(?:不得|不能|不许|禁止)))")


def decision_authority(value, continuation):
    """Check each mention separately. A proviso cannot excuse a second, real grant."""
    required = set()
    granted = False
    for match in GRANT.finditer(value):
        owner = re.match(r"我|(?:i|we) ", match[0], re.I)
        before = continuation + value[:match.start()]
        if owner and (CONSENT_PREFIX.search(before) or CONSENT_SUFFIX.match(value[match.end():])):
            required.add(match.end())
        else:
            granted = True
    # GRANT_CHOICE also catches bare permissions such as 允许发布 and
    # overlaps GRANT when a wrapped proviso starts with the owner's words.
    return bool(required), granted or any(m.end() not in required for m in GRANT_CHOICE.finditer(value))


class Decisions:
    """Keep source ranges for choices. The task and file rules have their own extractors."""

    def __init__(self, text, request="", source_offset=0):
        request, closing = closing_after_prefix(request, text, source_offset) or (request, None)
        tail = list(segments(request[closing.end():])) if closing else []
        self.formatted = bool(SEPARATOR.search(text) or (tail and layout_only(tail[-1][1])))
        self.starts, self.pins, self.pending, self.related = {}, {}, {}, {}
        self.omitted = set()
        # A ban recovered after a quote is not the original request's first line.
        self.excerpt = not (request and not request.startswith(text) and LIMIT.match(text))
        units = {s.index: s for s in sentences(text)}
        prefix_count = len(units)
        if closing:
            units.update((s.index, s) for s in conditions_after_quote(request, closing))
            if len(units) > prefix_count:
                text = request  # use the original offsets for both disjoint spans
        slots, previous = [], []
        filtered, qualifications, direct = set(), {}, {}
        for i, unit in units.items():
            body = unit.body
            tag = CHOICE.match(body)
            choice = tag or DECISION.match(body)
            if not choice and any(rx.match(body) for rx in (MILESTONE, SWITCH, GOAL, ACCEPT)):
                continue
            value = body[choice.end():].strip() if choice else body
            subject = ORDINAL_LIST.match(value) or PLURAL.match(value) or SINGULAR.match(value)
            predicate = value[subject.end():].lstrip() if subject else value
            wrapped = (previous and i - 1 in self.omitted and i - 1 not in filtered
                       and text[units[i - 1].end - 1] not in "。！；;.!" and not choice and not subject)
            required, granted = decision_authority(value, units[i - 1].body if wrapped else "")
            qualified = (required or CONDITION.search(predicate) or MAYBE.search(value) or TAIL.match(predicate)
                         or (subject and re.search(r"撤回|作废|取消|撤销", predicate)))
            if choice:
                self.starts[i] = unit.start
            if choice and not (slots and subject and qualified):
                # Reserve even denied, empty and oversize choices. They can
                # consume an ordinal but never supply a fact or an excerpt.
                slots.append(unit)
                previous = []
                original = text[unit.start + choice.end():unit.end].strip()
                denial = LEGACY_LIMIT.match(value) or (LIMIT.match(value) and re.search(
                    r"禁止|不得|不许|不能|\b(?:do not|never|must not)\b", value, re.I))
                if not value or (tag and len(original) > 160) or granted:
                    filtered.add(i)
                    continue
                if denial or not (qualified or any(int(h) > 23 or int(m) > 59 for h, m in TIME.findall(value))):
                    if tag:
                        direct[i] = original
                    continue
                selected = [unit]
            elif (slots and granted) or (not slots and GRANT.search(value) and not LIMIT.match(value)):
                filtered.add(i)
                if slots and (required or (subject and qualified)):
                    # A mixed clause cannot be quoted safely. Keep the
                    # proposal pending, without restoring the grant.
                    for target in targets(slots, value, previous):
                        if target.index not in filtered:
                            qualifications.setdefault(target.index, [target.index])
                continue
            elif slots and qualified:
                selected = targets(slots, value, previous)
                if not selected:
                    continue
            elif (wrapped and not layout_only(body) and not any(rx.match(body) for rx in (
                      LIMIT, LEGACY_LIMIT, LEGACY_NEXT, LEGACY_CHECK, PENDING))):
                # A line wrap inside a proviso extends the same source range.
                # Keep its physical position so later citations do not shift.
                selected = previous
            else:
                continue
            previous = selected
            self.omitted.add(i)
            for target in selected:
                if target.index not in filtered:
                    qualifications.setdefault(target.index, []).append(i)

        self.omitted.update(filtered)
        self.omitted.update(qualifications)
        self.pins = {i: v for i, v in direct.items() if i not in self.omitted}
        first_end = len(text.splitlines()[0])
        if filtered and (SEPARATOR.search(text[:first_end]) or any(units[i].start < first_end for i in filtered)):
            self.excerpt = False
        # A standalone line of prose with a separate proviso is historically
        # searchable only as the whole request. Lists need the individual source.
        if (len(units) == prefix_count and len(slots) == 1 and "\n" not in text and self.excerpt and qualifications
                and slots[0].index not in qualifications[slots[0].index]):
            return

        # Coalesce only choices with exactly the same conditions. Appending
        # a condition never discards or reassigns an earlier one.
        groups = {}
        for i, tails in sorted(qualifications.items()):
            groups.setdefault(tuple(tails), []).append(i)
        for tails, selected in groups.items():
            first, last = selected[0], tails[-1]
            if units[first].start < first_end:
                self.excerpt = False
            if last > prefix_count or any(first < k < last for k in filtered):
                # A contiguous quotation would expose excluded material.
                # Save the exact disjoint sources with explicit cross-links.
                linked = set(selected) | set(tails)
                for k in linked:
                    self.related.setdefault(k, set()).update(linked)
                    self.pending[k] = text[units[k].start:units[k].end]
            else:
                self.pending[first] = text[units[first].start:units[last].end]


# Only the immediate continuation of this owner statement can qualify it
# here. Revoking an older, separately sourced rule is a different operation.
FILE_CONDITION = re.compile(
    r"^(?:if|when|until|unless|after|before|except|without|provided|subject to|only (?:if|when|during))\b"
    r"|^(?:only after (?:i|we) confirm|经我(?:们)?确认[之以]?后才生效)[。.!！;；]?$"
    r"|^(?:如[果需]|若|只有|除非|直到|仅[在当]|只[在当]|等|待|未经|须|需(?!要\[)|前提|条件)", re.I)
FILE_APPROVAL = re.compile(r"(?:if[ \t]+(?:i|we)[ \t]+approve|如果我(?:们)?批准)", re.I)
FILE_SUBJECT = re.compile(
    r"^(?:(?:这|那|上|前|该|本|此|以上|上述|之前|前述)一?(?:条|个|项)?(?:文件)?(?:限制|规则|要求|约束|指令)"
    r"|(?:this|that|the|these|those)(?: (?:above|previous|file|edit|editing))* "
    r"(?:restriction|rule|requirement|constraint|instruction)s?\b|it\b)", re.I)
FILE_CHANGE = re.compile(
    r"^(?:(?:我(?:们)?(?:现在|已(?:经)?)?)?(?:撤回|撤销|取消|解除|作废|收回)了?"
    r"|(?:(?:i|we) (?:hereby )?)?(?:withdraw|revoke|rescind|cancel|retract|lift|remove) )", re.I)


def names_file_rule(text):
    action = FILE_CHANGE.match(text)
    subject = FILE_SUBJECT.match(text[action.end():].lstrip() if action else text)
    return subject and re.search(r"文件|\b(?:file|edit|editing)\b", subject[0], re.I)


def qualifies_edit(text):
    if FILE_CONDITION.match(text):
        return not (labelled_question(text) or INDEPENDENT_COMMUNICATION.fullmatch(text))
    if action := FILE_CHANGE.match(text):
        return bool(FILE_SUBJECT.match(text[action.end():].lstrip()))
    if not FILE_SUBJECT.match(text):
        return False
    changed = re.sub(r"(?:没有|未|不(?:会|要|再)?)被?(?:撤回|撤销|取消|解除)|已(?:经)?确认生效[。.!！;；]?$"
                     r"|\b(?:not|never) (?:been )?(?:withdrawn|revoked|cancelled)\b", "", text, flags=re.I)
    return bool(re.search(r"撤回|撤销|取消|解除|作废|失效|不再|仅|只在|前提|条件|期间|批准|确认|签字"
                          r"|\b(?:withdrawn|revoked|rescinded|cancelled|canceled|lifted|removed|only|during|"
                          r"if|when|until|unless|before|after|no longer|subject to)\b", changed, re.I))


def independent_edit(text, unit, following):
    before = text[:unit.start].rstrip()
    if len(QUOTE.findall(before)) % 2:
        return False
    prior = before.splitlines()[-1].strip() if before else ""
    independent = re.compile(r"^(?:(?:本轮)?目标\s*[:：]|禁止|不要|不得|never\b|do not\b)", re.I)
    if prior and prior[-1] not in "。.!！;；":
        # A complete task line need not end in punctuation. Its label alone
        # cannot make a condition that continues onto the next line complete.
        if not any(rx.match(prior) for rx in (independent, SWITCH, GOAL, MILESTONE, CHOICE, DECISION)):
            return False
        label = MILESTONE.match(prior) or CHOICE.match(prior)
        # In a request such as 我需要你整理通知, 需 belongs to the request head.
        value = GOAL.sub("", prior[label.end():] if label else prior, count=1).strip()
        if not behavior_check.literal_file_rule(prior) and (
                not value or value.endswith((",", "，", ":", "：")) or MAYBE.search(value)
                or CONDITION.search(value) or re.search(r"(?:审核|审批|通过|复核)[前后]$", value)):
            return False
    return (not following or text[unit.end-1] in "。.!！;；"
            or independent.match(following) or labelled_question(following))


# A separate delivery instruction ("只在聊天里给出结果") must not
# release an existing ban merely because it starts with a conditional word.
BAN_TIMING = re.compile(r"生效|适用|期间|[之以][前后]|(?:确认|批准|签字|审核)[前后]|除非|仅当|只有|未经|直到"
                        r"|\b(?:effective|applies|only (?:if|when|during|after)|until|unless|subject to|approved|confirmed)\b", re.I)
# A bare time heading can introduce a ban. A label without its contents
# or a clause such as "Only during review does this rule apply:" cannot.
BAN_WINDOW = re.compile(r"(?:[仅只]在[^,，:：]+期间|only during (?:the )?[a-z][a-z-]*(?: (?:review|period|phase))?)\s*[:：]", re.I)


# Delay a complete report or summary delivery as its own pending instruction.
DEFERRED_COMMUNICATION = re.compile(
    r"(?:待|经|等(?:待)?)(?:我(?:们)?)?(?:确认|审核)[之以]?后[ \t]*[，,]?[ \t]*再[ \t]*(?:提交|发送|发)(?:报告|摘要)[。.!！;；]?")


def qualifies_file_ban(text):
    return (qualifies_edit(text) and not DEFERRED_COMMUNICATION.fullmatch(text)
            and (FILE_SUBJECT.match(text) or FILE_CHANGE.match(text) or BAN_TIMING.search(text)))


def opens_file_ban(text, unit):
    # "Only during review:" introduces the next rule. A separate pending
    # item, e.g. "待确认：纸张尺寸", is not a prerequisite for that rule.
    return (text[unit.end-1] not in "。.!！?？;；" and
            (re.fullmatch(r"经我确认后[：:]?", unit.body) or FILE_CONDITION.match(unit.body)
             and re.search(r"^(?:only during\b|[仅只]在.+期间)|[,，:：]$", unit.body, re.I)))


def extract(text, *, owner=False, decisions=None):
    if opaque(text):
        return
    retraction = owner and owner_retraction(text)
    units = list(sentences(text))
    handoff_opener = (len(units) >= 3 and units[0].body.startswith("当前目标")
                      and units[1].body == HANDOFF_CHECK and units[2].body == HANDOFF_BOUNDARY)
    for unit in units:
        index, sentence = unit.index, unit.body
        if handoff_opener and index == 2:
            # The documented opener makes this a verification step for the goal.
            continue
        if decisions and index in decisions.omitted:
            if index in decisions.pending:
                yield index, "decision", decisions.pending[index], None, True
            continue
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
        # At the start of a turn the sentence reader can already have folded
        # "If I approve." into the literal rule. Keep its original source id.
        if grants:
            parts = TERMINATOR.split(sentence, maxsplit=1)
            if len(parts) == 2 and FILE_APPROVAL.fullmatch(parts[1].strip()):
                rule = behavior_check.literal_file_rule(parts[0])
                if rule and rule[0] == "only":
                    phrase = text[unit.start:unit.end]
                    yield index, "constraint", phrase if len(phrase) <= 240 else sentence, None, True
                    continue
        fmt = next(((op, m.groups()) for op, rx in FORMATS if (m := rx.fullmatch(shape))), None)
        if retraction and (owner_format := OWNER_FORMAT.fullmatch(shape)):
            fmt = ("withdraw", (owner_format[1] or owner_format[2],))
        uncertain = bool(MAYBE.search(shape))
        wrapped = wrapped_without(sentence)
        if wrapped and (wrapped["review"] or wrapped["item"] or wrapped["gap"].count("\n") > 1):
            uncertain = True
        literal = behavior_check.literal_file_rule(sentence)
        if literal:
            following = units[index].body if index < len(units) else ""
            introduced = (index+1 < len(units) and opens_file_ban(text, units[index])
                          and behavior_check.literal_file_rule(units[index+1].body))
        if literal and literal[0] == "ban":
            kind = "constraint"
            # A sentence boundary need not end the owner's qualification.
            # Keep the ban's own source index, even with a leading condition.
            prior = units[index-2] if index > 1 else None
            prefix = prior and opens_file_ban(text, prior)
            suffix = qualifies_file_ban(following) and not introduced
            if prefix or suffix:
                uncertain = True
                phrase = text[prior.start if prefix else unit.start:units[index].end if suffix else unit.end]
                if len(phrase) <= 240 and not GRANT.search(phrase):
                    sentence = phrase
        elif literal and literal[0] == "only":
            kind = "constraint"
            next_ban = introduced and introduced[0] == "ban" and BAN_WINDOW.fullmatch(following)
            qualifier = index
            if index+1 < len(units):
                # A pending detail or separate communication can be followed
                # by an explicit reference to the preceding file rule.
                later = units[index+1].body
                if ((labelled_question(following) and (FILE_SUBJECT.match(later) or FILE_CHANGE.match(later)))
                        or (INDEPENDENT_COMMUNICATION.fullmatch(following) and names_file_rule(later))):
                    qualifier = index+1
            condition = units[qualifier].body if qualifier < len(units) else ""
            if qualifies_edit(condition) and not next_ban:
                uncertain = True
                if (not GRANT.search(condition) or FILE_APPROVAL.fullmatch(condition)) and units[qualifier].end - unit.start <= 240:
                    sentence = text[unit.start:units[qualifier].end]
            elif not independent_edit(text, unit, following):
                uncertain = True
        elif labelled_question(sentence) or DEFERRED_COMMUNICATION.fullmatch(sentence):
            kind = "pending"
        elif retraction or fmt or (uncertain and re.search(r"output format|(?:输出|导出|交付)格式", shape, re.I)):
            kind = "decision"
        else:
            kind = next((k for k, r in (("acceptance", ACCEPT), ("acceptance", WORDING_TEST), ("constraint", LIMIT), ("pending", PENDING),
                                        ("decision", DECISION), ("goal", GOAL)) if r.search(shape)), None)
        if kind:
            yield index, kind, sentence, fmt, uncertain
    # Only linked, pending provisos can be outside the owner prefix. Never
    # feed the quotation or its tail to the ordinary fact or rule extractors.
    if decisions:
        for index, sentence in sorted(decisions.pending.items()):
            if index > len(units):
                yield index, "decision", sentence, None, True


def collect(state, text, turn, source_offset=0, decisions=None):
    for index, kind, sentence, fmt, uncertain in extract(text, owner=True, decisions=decisions):
        facts = state.setdefault("naturalFacts", [])
        ref = f"{turn}#{index + source_offset}"
        if any(f["source"] == ref for f in facts):
            continue
        entry = dict(factKind=kind, text=sentence, source=ref, status="candidate" if uncertain else "stated", version=1)
        if decisions and index in decisions.related:
            entry["relatedSources"] = [f"{turn}#{i + source_offset}" for i in sorted(decisions.related[index])]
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


def active_rows(state, *, for_checks=False):
    import behavior_check
    from context_card import pin_key

    for row in state.get("naturalFacts", ()):
        if row["status"] == "superseded" or retired_file(row):
            continue
        if behavior_check.rules([row]):
            turn, _, index = row["source"].rpartition("#")
            origin = state.get("fileOrigins", {}).get(turn, {})
            bound = origin.get("rules", {}).get(index)
            if (not origin.get("message") or origin.get("conflict") or not bound or bound[0] != pin_key(row)):
                # Retain the same local write checks. No other projection can
                # certify the speaker from a turn number and wording alone.
                yield dict(row, kind="待核验", sourceStatus="来源待核验",
                           status=row["status"] if for_checks else "candidate")
                continue
        yield dict(row, kind=LABELS[row["factKind"]] if row["status"] == "stated" else "待核验")


def retired_file(row):
    return row["factKind"] == "constraint" and row["status"] == "withdrawn"


def sentence_spans(text):
    """Pair the original sentence number with its exact location and punctuation."""
    cursor = 0
    for index, sentence in segments(text):
        pos = text.index(sentence, cursor)
        cursor = end = pos + len(sentence)
        while end < len(text) and text[end] in ".!。！;；":
            end += 1
        yield index, sentence, pos, end


def omit_sentences(text, indexes):
    # Drop only the mapped clauses. Uncollected siblings retain their wording.
    cursor, out = 0, []
    for index, _, pos, end in sentence_spans(text):
        if index in indexes:
            out.append(text[cursor:pos])
            cursor = end
    return ("".join(out) + text[cursor:]).strip()
