// Local, deliberately conservative grammar. Facts describe what the owner said;
// they never confer an execution permission. Keep conditions and order verbatim.
const marker = /(?:^\s*(?:>|~~~|\x60{3}|["“「『])|\b(?:example|quoted?|quotation|hypothetical|said|says|told|writes|wrote|instructed|according to|for reference|replied|suppose|for instance)\b|(?:例如|比如|举例|假如|引用|转述|示例|有人说|他说|她说|文档写着|文档写道|引述|据称|原话|范例)|[“「『”」』]|")/imu
// A quoted reference can begin after an ordinary owner sentence. Catch
// its attribution before parsing any apparent task switches inside it.
const attributedQuote = /(?:写着|写道|记载|说道)\s*[:：]?\s*['‘“"「『]/u
const literalWording = /^(?:(?:'[^'‘’。！？；;!?\r\n]+'|‘[^'‘’。！？；;!?\r\n]+’)[^'‘’]*)+$/u
export const request = /^(?:请(?:先|你|帮|继续|完成|把|将|检查|为)|帮我|我需要|please\b)/iu
export const prohibition = /^(?:不要|不得|禁止|严禁|不能|切勿|不许|务必不要|不(?:改|碰|部署|上传|联网|发布|操作|打开|创建)|never\b|do not\b|don't\b|must not\b)/iu
const surface = /(?:封面|封底|扉页|首页|标题页|海报|卡片|横幅|标签|包装|页眉|页脚)(?:上)?/u
const requestedCopy = new RegExp('^(?:请?(?:让|使|令)' + surface.source +
  '|' + surface.source + '(?:应当|应该|需要|应|要|必须))写着', 'u')

export function reportedText(text) {
  if (marker.test(text)) return true
  if (!/(?:写着|写道|记载|说道)/u.test(text)) return false
  // Check each clause. Only the introduction can establish that a direct
  // instruction describes desired wording, never a command inside the report.
  for (const {segment} of sourceSpans(text)) {
    const span = segment.trimStart()
    const intro = referenceIntro.exec(span)?.[0]
    if (!intro) {
      // A literal label on a requested deliverable is not an attributed instruction.
      const label = /^(?:本轮)?目标\s*[:：]\s*/u.exec(span) ?? switchGoal.exec(span)
      const content = label && span.slice(label[0].length)
      // In an explicit task label, a relative clause describes the requested
      // object independently of which verb the owner used to request it.
      const copy = content && /写着\s*(?=['‘])/u.exec(content)
      const wording = copy && content.slice(copy.index + copy[0].length)
      if (wording && literalWording.test(wording) && (
        /['’]的[\p{L}\p{N}]/u.test(wording) ||
        requestedCopy.test(content)
      )) continue
      if (attributedQuote.test(span)) return true
      continue
    }
    // A complete success condition can put its predicate last.
    // Do not use that predicate to legitimize a separate command in a report.
    const condition = accept.test(span) && (/^(?:只有|等到|必须)/u.test(intro) ||
      /^(?:封面|封底|扉页|首页|标题页|海报|卡片|横幅|标签|包装|页眉|页脚)(?:上)?写着(?!只有|等到|必须|验收|完成标准)[^，。；！？,;!?\n]{1,60}才算(?:完成|通过)[。.!！]?\s*$/u.test(span))
    if (!prohibition.test(intro) && !classify(intro) && !condition) return true
    if (attributedQuote.test(span) && !literalWording.test(span.slice(intro.length))) return true
  }
  return false
}
export const uncertain = /\b(?:perhaps|maybe|might|possibly|could we|not sure|consider(?:ing)?)\b|或许|可能|也许|不确定|要不|考虑|[?？]/iu
export const foldedCondition = text => /\r?\n/u.test(text) && /(?:[,，;；][ \t]*$|^[ \t]*(?:until\b|unless\b|if\b|except\b|but\b|only (?:if|when)\b|如果|只有|除非|直到|但是|仅在|在.+之[前后]))/imu.test(text)
const givenPermission = /\b(?:i|we)\s+(?:approve|authori[sz]e|permit|allow)\b|(?:我已?|我们)(?:批准|授权|允许)/iu
const switchGoal = /^(?:(?:新任务|换个任务|切换任务|new task|switch (?:the )?tasks?)\s*[:：]\s*|(?:switch (?:the )?tasks? to|切换[到为](?:新)?任务)\s*(?:[:：]\s*|\s+))(?=\S)/iu
const goal = /^(?:(?:please|help me|i(?: would like| want| need) (?:you )?to|our (?:goal|task) is to)\s+\S|(?:帮我|请帮我|我想(?:让你)?|我需要你|请你|请(?:将|把|整理|完成|制作|准备|写|总结|生成)|本次任务是|这次(?:要|请))\S)/iu
const ban = /(?:\b(?:do not|don't|must not|never|only after|only if|only use|must be|must remain|must stay|cannot|must keep|must first)\b|不要|必须|不得|不能|禁止|不许|不准|不允许|严禁|只能|务必|切勿)/iu
const accept = /\b(?:the task is complete when|done when|(?:acceptance|success) criteri(?:a|on)|consider .{1,70} complete (?:when|only if)|only counts as (?:done|complete) (?:when|if))\b|才算(?:完成|通过)|验收(?:条件|标准)(?:是|为|[:：])|完成标准(?:是|为|[:：])/iu
const pending = /^(?:(?:we|i) (?:still )?need\b|(?:we are |we're )?still (?:waiting for|missing)\b|still missing\b|to be (?:confirmed|determined)\b|还(?:缺|差|待|需(?:要)?确认)|尚(?:缺|待)|待(?:确认|决定|补充))/iu
const decision = /^(?:we(?:'ve| have)? decided\b|i(?:'ve| have)? decided\b|let's (?:use|choose|go with)\b|(?:我们|我)(?:已)?决定|就(?:用|定)|决定(?:用|选择|采用))/iu
const retraction = /^(?:(?:i|we) (?:hereby )?(?:withdraw|retract|take back|rescind|cancel) (?:the|my|our) (?<item>[a-z0-9][a-z0-9 ’'+-]{0,90}) (?:request|instruction|requirement)|我(?:们)?(?:这次|本次|现在)?也?(?:撤回|撤销|撤掉|取消)(?<object>[\p{L}\p{N}]{1,60}?)(?:的)?(?:要求|请求|指示|指令)|(?<topic>(?:(?![说称提问写否没不别勿请莫]|强调)[\p{L}\p{N}]){1,24}?)(?:这次|本次|现在)我(?:们)?也?(?:撤回|撤销|撤掉|取消)了?(?<directive>[，,] *(?:别|不要|不用|不再)[\p{L}\p{N}]{1,40})?)[。.!！]?$/iu
const qualified = /\b(?:if|when|unless|until|before|after|except|provided|without|but|and|or|only|assuming|as long as|subject to|permission|approval|authorization|allow|permit|example|suppose|hypothetical)\b|如果|假如|假设|若|要是|除非|前提|条件|只有|仅当|一旦|等到|才(?:能|可以)|[之以][前后]|并非|认为|以为|误解|误会|觉得|主张|猜测|理解|断定|他人|转告|表示|告诉|批准|获准|授权|同意|允许|许可|比如|例如|示例|引用|转述|引述|据称|原话|传言|传闻|听闻|据说|谣传/iu
const referenceIntro = /^(?:(?:the|a|an|this|that|my|our|last|earlier|previous|old)(?: [a-z][a-z0-9’'-]*){0,9} (?:said|says|writes|wrote)\b|[\u3400-\u9fff]{1,40}(?:写着|写道|记载|说道))[ \t]*[:：]?[ \t]*/iu
const quote = /["“”「」『』‘]|(?<![a-z0-9])['’]|['’](?![a-z0-9])/iu
const quoteEnd = new Map([['"','"'],["'","'"],['“','”'],['‘','’'],['「','」'],['『','』']])
const referenceEnd = /^[ \t]*([.!。！;；，]|\r?\n)\s*/u
const historical = /^(?:(?:that|this|it) (?:was|describes?|described|applied to|referred to) [^.!?;:\r\n]*\b(?:old|earlier|prior|former|original|previous|last|past)\b[^.!?;:\r\n]*[.!]|(?:那|这)(?:只是|是|说的是|指的是)[^。！？；：\r\n]{0,40}(?:时|旧版|此前|先前|上一[版轮次]|前一[版轮次])[^。！？；：\r\n]{0,20}(?:做法|安排|方案|版本|记录|说法|要求)[。！])$/iu

function ownerRetraction(text, mention = false) {
  const match = retraction.exec(text)
  // For a topic-first phrase, require the owner to give a direct follow-up.
  // A negated mention can keep scope without ever asserting a decision.
  if (!mention && match?.groups.topic && (!match.groups.directive ||
      !/^(?:这份|这张|原来的|原有的)?(?:附页|附件|附录|封面|封底|插页|插图|目录|页码|水印|图表|摘要|地图|签收页)$/u.test(match.groups.topic))) return false
  return (match || retractedFormat(text.replace(/[。.!！]$/u,''))) && !(
    uncertain.test(text) || givenPermission.test(text) || reportedText(text) || qualified.test(text))
}
function retractedFormat(text) {
  const match = /^(?:i|we) (?:hereby )?(?:withdraw|retract|take back|rescind|cancel) (?:the|my|our) (\S+) output format (?:requirement|request|instruction)$/iu.exec(text) ??
    /^我(?:们)?(?:这次|本次|现在)?也?(?:撤回|撤销|撤掉|取消)(\S+?)(?:输出|交付|导出)格式(?:的)?(?:要求|请求|指示|指令)$/iu.exec(text)
  return match && format.test(match[1]) ? match : null
}
function retractionFact(text) {
  const name = retractedFormat(text)
  return { kind:'decision', status:'stated', ...(name ? {edit:{op:'withdraw',before:name[1].toLowerCase()}} : {}) }
}

const format = /^[a-z0-9][a-z0-9._+-]{0,31}$/iu
const norm = s => s?.toLowerCase()
function fmt(text) {
  const change = /^(?:change|switch) (?:the )?output format from (\S+) to (\S+)$/iu.exec(text) ??
    /^(?:把|将)?输出格式从\s*(\S+?)\s*(?:改为|改成|换成)\s*(\S+)$/u.exec(text)
  if (change && format.test(change[1]) && format.test(change[2])) return { op:'replace', before:norm(change[1]), value:norm(change[2]) }
  const drop = /^(?:withdraw|remove|cancel) (?:the )?(\S+) output format requirement$/iu.exec(text) ??
    /^(?:撤销|取消)\s*(\S+?)\s*(?:的)?输出格式要求$/u.exec(text)
  if (drop && format.test(drop[1])) return { op:'withdraw', before:norm(drop[1]) }
  const set = /^use (\S+) as (?:the )?output format$/iu.exec(text) ??
    /^(?:the )?output format (?:is|should be) (\S+)$/iu.exec(text) ??
    /^输出格式(?:为|用|采用|是)\s*(\S+)$/u.exec(text)
  if (set && format.test(set[1])) return { op:'set', value:norm(set[1]) }
  if (/\boutput format\b|输出格式/iu.test(text)) return { op:'unspecified' }
  return null
}

function classify(text) {
  // An approval prerequisite is not a positive grant. Mask only that exact
  // conditional phrase for the grant test; preserve the complete original clause.
  const grantTest=text.replace(/^(?:(?:until|unless|before) (?:I approve|the owner approves)|未经(?:我|机主|用户)?(?:明确)?批准)(?=[,，]\s*(?:do not\b|never\b|不得|不要|禁止))/iu,'')
  if (text.length > 750 || givenPermission.test(grantTest)) return null
  const edit = fmt(text)
  const kind = edit ? 'decision' : accept.test(text) ? 'acceptance' :
    (switchGoal.test(text) ? 'goal' : pending.test(text) && !goal.test(text) ? 'pending' : ban.test(text) ? 'constraint' :
      decision.test(text) ? 'decision' : goal.test(text) ? 'goal' : null)
  if (kind === null) return null
  return { kind, status: uncertain.test(text) || edit?.op === 'unspecified' ? 'candidate' : 'stated',
    ...(edit ? { edit } : {}), ...(switchGoal.test(text) ? { startsTask:true } : {}) }
}

// Do not split on decimals, commas, semicolons or a line break inside a
// conditional. Unsupported continuations remain a single candidate, not a ban.
export function naturalRows(text, { owner = false } = {}) {
  if (!text || text.length > 8192) return []
  if (reportedText(text)) {
    if (!owner) return []
    const { prefix, extra = [], withdrawn = [] } = referenceParts(text)
    // Keep source locations intact when a withdrawal affects only one clause.
    const rows = prefix ? naturalRows(prefix, { owner:true }).filter(r =>
      r.startsTask || !withdrawn.some(target => withdrawnRequest(target, r.text))) : []
    rows.push(...extra)
    return rows
  }
  if (foldedCondition(text)) {
    const parsed = classify(text)
    return [{ line:0, clause:0, text, ...(parsed ? { ...parsed, status:'candidate' } : {}) }]
  }
  const rows = []
  const withdrawal = owner && ownerRetraction(text)
  for (const {line,clause,segment} of sourceSpans(text)) {
    const sentence = segment.trim().replace(/[。.!！?？;；]+$/u,'')
    if (!sentence) continue
    const parsed = withdrawal ? retractionFact(sentence) : classify(sentence)
    rows.push({line,clause,text:sentence,...(parsed ?? {}), ...(/[?？]$/u.test(segment.trim()) && parsed ? {status:'candidate'} : {})})
  }
  return rows
}

function* sourceSpans(text) {
  for (const [line,raw] of text.split(/\r?\n/u).entries()) {
    const segments = []
    let start = 0
    // Slice the source, never reconstruct it: punctuation/spacing inside a
    // condition belongs to that condition. A capital letter is not a boundary.
    for (const match of raw.matchAll(/[。！？;；]|[.!?](?=\s|$)/gu)) {
      const end = match.index + match[0].length
      const next = raw.slice(end).trimStart()
      const prefix = raw.slice(start, match.index).trimEnd()
      const qualifier = /^(?:unless|except|but|only if|provided that|subject to)\b|^(?:除非|但(?:是)?|不过|前提是|例外|除外)/iu
      const head = /^(?:for reference|for instance|according to|here is|please|help|i|we|our|the|it|new|switch|only|before|after|until|unless|once|when|if|never|do|don't|must|change|use|withdraw|remove|cancel|still|acceptance)\b/iu
      const abbrev = /(?:\b(?:dr|mr|mrs|ms|prof|sr|jr|st|vs|etc|fig|no)|\b[a-z]|(?:\b[a-z]\.)+[a-z])$/iu
      const attached = ban.test(prefix) && !accept.test(next) && /^(?:until|if|when|after|before|without)\b|^(?:直到|如果|只有|待|未获|要是)/iu.test(next)
      if (attached || qualifier.test(next) || match[0] === '.' && next && (abbrev.test(prefix) || !(head.test(next) || switchGoal.test(next)))) continue
      segments.push(raw.slice(start, end))
      start = end
    }
    if (start < raw.length) segments.push(raw.slice(start))
    for (const [clause,segment] of segments.entries()) {
      yield {line,clause,segment}
    }
  }
}

// On attributed input, the only safe scope transition is an explicit owner
// switch before the reference starts. Knowing the scope does not by itself
// permit storing the prefix: a later exception can qualify any kind of fact.
export function beforeReference(text) {
  const { prefix, withdrawn } = referenceParts(text)
  if (!withdrawn?.length) return prefix
  // Legacy records cite source lines. Keep the contiguous prefix before
  // a withdrawn clause, including requirements, without joining fragments.
  return prefix.split(/\r?\n/u).map(line => {
    if (!withdrawn.some(target => target.test(norm(line)))) return line
    let end = 0
    for (const {segment} of sourceSpans(line)) {
      if (withdrawn.some(target => withdrawnRequest(target, segment.trim().replace(/[。.!！?？;；]+$/u,'')))) break
      end += segment.length
    }
    return line.slice(0,end)
  }).join('\n')
}

function withdrawnRequest(target, text) {
  const value = norm(text)
  if (target.exec(value)?.[0] === value) return true
  if (ban.test(text) || !(goal.test(text) || request.test(text))) return false
  // Match the request's object, not another deliverable that mentions it.
  const object = value.replace(/^(?:(?:please|help me|i (?:would like|want|need) you to)\s+[a-z]+\s+|(?:帮我|请(?:你)?(?:帮我)?|我想请你|我需要你)(?:先)?(?:做|准备|生成|整理|编写|写|汇总|检查|修改|核对|修复|设计|更新|开发|实现))\s*/u, '')
    .replace(/^(?:(?:the|an?|my|our)\s+|这份|这张|一份|一张)/u, '')
  return target.exec(object)?.[0] === object
}

function withdrawnItem(row) {
  if (row?.kind !== 'decision' || row.edit) return
  const match = retraction.exec(row.text)?.groups
  const item = norm((match?.item || match?.object || match?.topic)?.replace(/^(?:这份|这张|原来的|原有的)/u,''))
  // No ASCII word fragments: "map" and "roadmap" are different items.
  if (item) return new RegExp('(?<![a-z0-9_])' + item.replace(/[.*+?^$()|[\]{}\\]/gu, '\\$&') + '(?![a-z0-9_])', 'u')
}

// Recognize independent follow-ups only to preserve the earlier instructions.
// Never turn an unrecognized qualification into a new unconditional rule.
function independentFollowup(text) {
  const unsafe = value => uncertain.test(value) || givenPermission.test(value) || reportedText(value)
    || quote.test(value) || /\byou\s+(?:can|may|are (?:allowed|authorized) to)\b/iu.test(value)
  const description = /^[^.!?。！？\r\n]+[.!。！]/u.exec(text)?.[0]
  if (description && historical.test(description)) {
    if (description.length > 120 || qualified.test(description) || unsafe(description)) return false
    text = text.slice(description.length).trimStart()
    if (!text) return true
  }
  // Preserve the owner's earlier instructions, never the sample retraction.
  const example = /^(?:treat the next sentence as an example|imagine someone saying this)[.!]\s+/iu.exec(text)
  if (example) {
    const sample = text.slice(example[0].length)
    const closer = quoteEnd.get(sample[0])
    if (!closer) return Boolean(ownerRetraction(sample))
    const close = matchingQuote(sample.slice(1), closer)
    return Boolean(close && /^[.!。！]?$/u.test(sample.slice(close.index + 2).trim()))
  }
  if (unsafe(text)) return false
  const parts = Array.from(sourceSpans(text), ({segment}) => segment.trim()).filter(Boolean)
  return parts.length > 0 && parts.every(sentence => {
    // A criterion may list multiple checks or describe an approval record.
    // Look for an explicit change of authority within this criterion.
    if (accept.test(sentence)) {
      return !/\b(?:unless|except|but|provided that|subject to|no longer|allow(?:s|ed)?|permit(?:s|ted)?|authori[zs](?:e|es|ed)|withdraw(?:s|n)?|revok(?:e|ed)|waiv(?:e|ed)|cancel(?:s|led|ed)?|lift(?:s|ed)? (?:the |this )?(?:ban|restriction))\b|除非|例外|除外|但|前提|授权(?!记录|书|文件)|同意(?!书|记录)|允许|许可(?!证|文件|书|记录)|取消|解除|撤回|撤销|作废|不再|豁免/iu.test(sentence)
    }
    if (/[,，;；]|例外|另有|除外|改为|取消|撤回|撤销|作废|解除|可以|忽略|放宽|不再|豁免|\b(?:change|cancel|remove|revoke|drop|replace|lift|instead|exception|withdraw|retract|rescind|ignore|waive|no longer)\b/iu.test(sentence)) return false
    return !qualified.test(sentence) && (goal.test(sentence) || request.test(sentence) ||
      prohibition.test(sentence) || pending.test(sentence) || decision.test(sentence) ||
      /^(?:需要|已提供)\[[^\]]{1,80}\][:：].+/u.test(sentence))
  })
}

export function referenceParts(text, { scopeOnly = false } = {}) {
  if (text.length > 8192 || !reportedText(text)) return { prefix:'' }
  let cursor = 0, switchEnd = 0
  for (const {segment} of sourceSpans(text)) {
    const start = text.indexOf(segment,cursor)
    cursor = start + segment.length
    if (reportedText(segment)) {
      const prefix = text.slice(0,start).trimEnd()
      const reference = text.slice(start).trimStart()
      const intro = referenceIntro.exec(reference)?.[0]
      if (switchEnd && (!intro || !quoteEnd.has(reference.slice(intro.length).trimStart()[0]))) return { prefix }
      let extra = []
      // Without a prior explicit switch, an ambiguous quoted tail must
      // quarantine the former task in both the scope and capture paths.
      if (!scopeOnly || !switchEnd) {
        const end = closedReferenceEnd(reference)
        const tail = end && reference.slice(end).replace(/^[\s.!。！;；，]+/u,'').trimEnd()
        if (tail) extra = ownerAfterReference(text, text.length - reference.length + end)
        if (!end || (tail && !extra.some(row => row.kind) && !independentFollowup(tail))) {
          // Without a closed attribution, later lines have uncertain scope.
          // A closed quotation protects its internal line breaks, whereas
          // ambiguous new lines after it still require confirmation.
          const unownedLine = end
            ? Boolean(tail && /\r?\n\s*\S/u.test(reference.slice(end)))
            : Boolean(intro && /\r?\n\s*\S/u.test(reference))
          // A clear, unquoted attribution starts after independent owner
          // clauses. Nothing in the report may become part of those rows.
          if (prefix && intro && !switchEnd && !unownedLine &&
              !quoteEnd.has(reference.slice(intro.length).trimStart()[0])) {
            const rows = naturalRows(prefix)
            if (rows.length && rows.every(r => r.kind && !r.startsTask)) return { prefix, extra }
          }
          return { prefix:switchEnd ? text.slice(0,switchEnd).trimEnd() : '', extra, unownedLine }
        }
      }
      const withdrawn = extra.map(withdrawnItem).filter(Boolean)
      if (switchEnd) return { prefix, extra, withdrawn }
      if (prefix && intro && quoteEnd.has(reference.slice(intro.length).trimStart()[0])) {
        const rows = naturalRows(prefix)
        if (rows.length && rows.every(r => r.kind && !r.startsTask)) return { prefix, extra, withdrawn }
      }
      return { prefix:'', extra }
    }
    if (switchGoal.test(segment.trim()) && !uncertain.test(segment)) switchEnd = cursor
  }
  return { prefix:'' }
}

function matchingQuote(text, closer) {
  const expected = [closer]
  for (const match of text.matchAll(new RegExp(quote, 'giu'))) {
    let index = match.index
    while (index > 0 && text[index - 1] === '\\') index--
    if ((match.index - index) % 2) continue
    const mark = match[0]
    if (mark === expected.at(-1)) {
      expected.pop()
      if (!expected.length) return match
    } else if (mark === "'" || mark === '’') {
      if (match.index && /[a-z0-9]/iu.test(text[match.index - 1])) continue
      if (mark === '’') return null
      expected.push(mark)
    } else if (quoteEnd.has(mark)) {
      expected.push(quoteEnd.get(mark))
    } else return null
  }
  return null
}

function closedReferenceEnd(text) {
  if (/[<>\x00\x60]|~~~/u.test(text)) return null
  const intro = referenceIntro.exec(text)
  if (!intro || qualified.test(intro[0]) || uncertain.test(intro[0])) return null
  const afterIntro = text.slice(intro[0].length).trimStart()
  const opening = quote.exec(afterIntro)
  if (!opening || opening.index !== 0 || !quoteEnd.has(opening[0])) return null
  const closing = matchingQuote(afterIntro.slice(1), quoteEnd.get(opening[0]))
  if (!closing || closing[0] !== quoteEnd.get(opening[0])) return null
  return text.length - afterIntro.length + closing.index + 2
}

function ownerAfterReference(text, afterQuote) {
  const end = referenceEnd.exec(text.slice(afterQuote))
  if (!end && !/[。.!！?？]/u.test(text[afterQuote-2])) return []
  const afterReference = afterQuote + (end?.[0].length ?? 0)
  const parts = Array.from(sourceSpans(text.slice(afterReference))).filter(r => r.segment.trim())
  const joined = end?.[1] === '，'
  const description = parts[0]?.segment.trim()
  if (description && historical.test(description)) {
    if (description.length > 120 || quote.test(description) || qualified.test(description) ||
        reportedText(description) || uncertain.test(description)) return []
    parts.shift()
  } else if (joined) return []
  // Keep the source line and clause of every owner statement. Unknown
  // material could qualify the whole tail, so do not keep a partial list.
  const lineOffset = text.slice(0,afterReference).split(/\r?\n/u).length - 1
  const quoteLines = text.slice(0,afterQuote-1).split(/\r?\n/u)
  const clauseOffset = Array.from(sourceSpans(quoteLines.at(-1))).length - Number(joined)
  const rows = []
  for (const part of parts) {
    const tail = part.segment.trim()
    const asserted = ownerRetraction(tail)
    const missing = pending.test(tail) && !uncertain.test(tail) && !givenPermission.test(tail)
      && !qualified.test(tail) && !reportedText(tail) && !quote.test(tail)
      && !/[,，;；:：]|\b(?:to|instead|except|but)\b|但是|可以|例外|改为/iu.test(tail)
    const mention = /^(?:(?:请勿|切勿|别|不要)(?:认为|以为|误解|误会)|[\p{L}\p{N}]{1,24}?强调)/u.exec(tail)
    if (!missing && !asserted && (parts.length !== 1 || !mention ||
        !ownerRetraction(tail.slice(mention[0].length), true))) return []
    const line = lineOffset + part.line
    const clause = part.clause + (line === quoteLines.length - 1 ? clauseOffset : 0)
    const sentence = tail.replace(/[。.!！]+$/u,'')
    rows.push({ line, clause, text:sentence, ...(asserted ? retractionFact(sentence) : missing ? {kind:'pending',status:'stated'} : {}) })
  }
  return rows
}

// Only match a replacement when the owner names the active value. An unmatched
// change is evidence of a possible conflict, never permission to erase a decision.
export function addNatural(facts, row, seq, session) {
  if (!row.kind) return
  const id = 'n'+seq+'-'+(row.line+1)+'-'+(row.clause+1)
  const source = { id:'m'+seq, session, seq, line:row.line+1, clause:row.clause+1 }
  const fact = { id, seq, kind:row.kind, text:row.text, status:row.status, source }
  if (row.edit && fact.status === 'stated') {
    const old = facts.findLast(f=>f.key === 'output-format' && f.status !== 'candidate')
    const active = old?.status === 'stated' ? old.value : undefined
    const { op,before,value } = row.edit
    // The original source/revision already witnesses a repeated choice.
    if (active !== undefined && value === active && (op === 'set' || op === 'replace' && before === active)) return
    if (op === 'set' && active !== undefined && value !== active || op !== 'set' && before !== active) {
      fact.status = 'candidate'
    } else {
      fact.key = 'output-format'
      fact.value = value
      fact.version = old ? old.version + 1 : 1
      if (old) {
        facts.splice(facts.indexOf(old),1)
        fact.supersedes = old.id
      }
      if (op === 'withdraw') fact.status = 'withdrawn'
    }
  }
  if (fact.status === 'stated' && fact.version === undefined) fact.version = 1
  facts.push(fact)
}
