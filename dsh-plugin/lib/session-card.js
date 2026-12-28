import { isDraftReference, resumesTask, textOfContent } from './core.js'
import { naturalRows, addNatural, reportedText, foldedCondition, uncertain, beforeReference, referenceParts, prohibition, request } from './natural-facts.js'

export const success = (text) => ({ kind: 'success', text })
export const failure = (text) => ({ kind: 'error', text })

function validEventRange(first, through) {
  return Number.isSafeInteger(first) && first >= 0 &&
    (through === Infinity || (Number.isSafeInteger(through) && through >= first))
}

// Inherited events are readable from a fork's log but do not belong to it.
export function* ownEvents(session, floor = 0, through = Infinity) {
  if (!validEventRange(floor, through) || !Number.isSafeInteger(session?.seq) || typeof session.eventAt !== 'function') return
  const first = session.inheritedEventCount ?? (session.header?.isSeeded ? session.seq : 0)
  if (!Number.isSafeInteger(first) || first < 0) return
  const end = session.seq
  for (let seq = Math.max(first, floor); seq < end && seq <= through; seq++) {
    const event = session.eventAt(seq)
    if (event?.seq === seq) yield event
  }
}

export function userText(event) {
  if (event.type !== 'user/message' || event.data?.role !== 'user' ||
      event.data.source?.kind !== 'user' || event.data.source.principal !== undefined) return ''
  const text = textOfContent(event.data.content).trim()
  return text.startsWith('/') ? '' : text
}

const goalLine = /^(?:本轮)?目标\s*[:：]\s*(.+)$/u
const continuingLines = /^(?:纠正\s+u\d+-\d+\s*[:：]|(?:需要|已提供)\[[^\]\r\n]+\]\s*[:：])/u
const priorities = { ban: 0, correction: 1, goal: 2 }
const credentials = /(?:\b(?:api[_. -]?(?:key|token|secret)|client[_. -]?secret|access[_. -]?token|refresh[_. -]?token|private[_. -]?key|password|passwd|credential|bearer)\b|\b[a-z][a-z0-9_]{1,80}_(?:secret|token|password|api_key|private_key)\b|密码|口令|凭据|令牌|私钥|密钥|-----BEGIN [^-]*PRIVATE KEY-----|\b(?:sk-|ghp_|github_pat_)[a-z\d_]{12,})/iu
const grantedAuthority = /(?:已授权|曾授权|可以授权|已批准|曾批准|(?:授权|批准|授予权限)\s*[:：]|(?:同意|允许)[^。\n]{0,30}(?:发布|部署|付款|删除|发送)|\b(?:authori[sz](?:e|ed|ation)|permissions?|approv(?:e|ed|al))\b)/iu

const privateCapture = /\S+@\S+\.\S+|\bpin\s*[:=]?\s*\d{4,}|api[_ -]?key|password|passwd|secret|token|authorization|bearer|口令|密码|密钥|凭据|验证码|(?:^|[_\W])(?:otp|ssh[_ -]?key)(?=[_\W]|$)|(?:sk-|gh[porsu]_|github_pat_|AKIA)[\w-]{8,}|BEGIN .*PRIVATE KEY/iu
export const containsCredential = text => credentials.test(text) || privateCapture.test(text)
export const privateOrAuthority = (text) => containsCredential(text) || grantedAuthority.test(text)

export function explicitCommand(session, { commandId, rawInput }) {
  const first = session.inheritedEventCount ?? (session.header?.isSeeded ? session.seq : 0)
  if (typeof commandId !== 'string' || !Number.isSafeInteger(session.seq) || !Number.isSafeInteger(first) ||
      typeof session.eventAt !== 'function') return null
  const event = session.eventAt(session.seq - 1)
  if (event?.seq < first || event?.type !== 'command/run' || event.data?.source?.kind !== 'user' ||
      event.data.source.principal !== undefined || event.data.name !== 'guard' || event.data.commandId !== commandId ||
      (event.data.args !== undefined && event.data.args !== rawInput)) return null
  return { session: session.id, command: commandId, seq: event.seq }
}

export function taskBoundary(text) {
  if (resumesTask(text)) return { kind: 'same' }
  const lines = text.split(/\r?\n/u).map((entry) => entry.trim())
  const line = lines.findLastIndex((entry) => goalLine.test(entry))
  if (line >= 0) {
    const bansOnly = lines.slice(0, line).every((entry) => entry === '' || prohibition.test(entry))
    return { kind: 'start', line: bansOnly ? 0 : line }
  }
  return { kind: lines.every((entry) => entry === '' || prohibition.test(entry) || continuingLines.test(entry)) ? 'same' : 'unknown' }
}

// The generated usage lines contain the otherwise private word "tokens".
// Only discount a whole numeric line when deciding whether to pause a task.
const draftUsage = /^- (?:当前计量：total≈|下一请求预估：|压缩次数：\d+；最近一次 (?:[\d/: .-]+|未知时间)，回收 ≈)\d+ tokens(?=\r?$)/gmu

// Purpose-limited task boundary: the handoff auditor still uses taskBoundary.
export function captureTaskBoundary(text, existing = false) {
  // A complete generated draft can exceed the free-text parser's input limit.
  if (isDraftReference(text)) {
    return { kind:containsCredential(text.replace(draftUsage, '')) ? 'unknown' : 'same' }
  }
  if (text.length > 8192 || containsCredential(text)) return { kind:'unknown' }
  const scope = referenceParts(text, { scopeOnly:true })
  text = scope.prefix || text
  if (reportedText(text)) {
    if (existing && naturalRows(text, { owner:true }).length) return { kind:'same' }
    if (scope.unownedLine) return { kind:'unknown' }
    // An explicitly quoted example is not a new instruction. Other mixed
    // messages may switch tasks; never leave the former scope active on a guess.
    const onlyQuotation = /^(?:(?:here is |here's )?(?:a |an )?(?:quote|quotation|example)\s*[:：]|(?:例如|举例|示例|引用)\s*[:：])/iu.test(text)
    // Pure reported examples have no power to rotate the task. An explicit
    // marker before ambiguous mixed material is still quarantined.
    const onlyReport = /^[\u3400-\u9fff]{0,30}(?:日志|记录|清单)(?:写着|写道|记载)/u.test(text) ||
      /^(?:according to|for reference|for instance)\b|^(?:文档写道|文档写着|据称|原话|转述|引述)/iu.test(text) ||
      /^(?:(?!please\b|do\b|never\b|new\b|switch\b)[a-z][\w'-]*\s+){1,5}(?:said|says|told|writes|wrote|instructed|replied)\b/iu.test(text)
    return { kind:onlyQuotation || onlyReport ? 'same' : 'unknown' }
  }
  const legacy = taskBoundary(text)
  if (legacy.kind === 'start' || resumesTask(text)) return legacy
  const rows = naturalRows(text, { owner:true })
  const explicit = rows.findLast(r => r.startsTask && r.status === 'stated')
  // A new instruction to edit the current work is not a different task.
  // Only an explicit task boundary is allowed to replace a known task.
  const goal = rows.find(r => r.kind === 'goal' && r.status === 'stated')
  const start = explicit ?? (!existing ? goal : undefined)
  if (start) return { kind:'start', line:start.line, clause:start.clause }
  if (existing && /[?？]$/u.test(text.trim())) return { kind:'same' }
  return legacy.kind === 'same' || (rows.length && rows.every(r => r.kind)) ? { kind:'same' } : { kind:'unknown' }
}

// Without a task, a format is a local statement to verify, never a task fact.
export function draftFormatNote(text, seq) {
  if (privateOrAuthority(text) || /[?？\r\n]/u.test(text)) return
  const rows = naturalRows(text)
  if (rows.length !== 1 || rows[0].status !== 'stated' || rows[0].edit?.op !== 'set') return
  return '本会话用户陈述（任务待确认）：' + rows[0].text + ' · 来源 m' + seq
}

/** Select explicit facts from the owned log. Other text remains available by lookup. */
export function readSessionCard(session, pins, scope) {
  // The owner's explicit session lookup omits scope. An unknown task must not fall back to that view.
  const first = scope === undefined ? 0 : scope?.first
  const { line: firstLine = 0, clause: firstClause = 0, through = Infinity } = scope ?? {}
  if (!validEventRange(first, through) || !Number.isSafeInteger(session?.seq) || first >= session.seq) {
    return { facts: [], items: [], candidateGoal: null, requirements: [] }
  }
  const facts = []
  const items = new Map()
  const requirements = new Map()
  let goal = null
  let candidateGoal = null
  for (const event of ownEvents(session, first, through)) {
    const original = userText(event)
    if (!original || containsCredential(original) || isDraftReference(original)) continue
    const text = beforeReference(original) || original
    if (!Array.isArray(event.data.content) || !event.data.content.every(b => b?.type === 'text' && typeof b.text === 'string')) continue
    if (scope) {
      for (const row of naturalRows(original, { owner:true })) {
        if (event.seq === first && (row.line < firstLine || row.line === firstLine && row.clause < firstClause)) continue
        addNatural(facts, row, event.seq, session.id)
      }
    }
    if (reportedText(text) || foldedCondition(text)) continue
    for (const [index, entry] of text.split(/\r?\n/u).entries()) {
      if (event.seq === first && (index < firstLine || index === firstLine && firstClause > 0)) continue
      const line = entry.trim()
      const id = `u${event.seq}-${index + 1}`
      const source = { id, seq: event.seq }
      const correction = /^纠正\s+(u\d+-\d+)\s*[:：]\s*(.+)$/u.exec(line)
      const taskGoal = goalLine.exec(line)
      const requirement = /^(需要|已提供)\[([^\]\r\n]{1,80})\]\s*[:：]\s*(.{1,500})$/u.exec(line)
      if (correction !== null) {
        const original = items.get(correction[1])
        const replacement = correction[2].trim()
        if (original?.kind === 'ban' && original.text !== replacement && prohibition.test(replacement) && !uncertain.test(replacement)) {
          items.delete(original.id)
          // Do not retain a stale natural-language view of an explicitly corrected ban.
          for (let n = facts.length - 1; n >= 0; n--) {
            if (`u${facts[n].seq}-${facts[n].source.line}` === original.id) facts.splice(n, 1)
          }
          items.set(id, { ...source, kind: 'ban', text: replacement, supersedes: original })
        } else if (goal?.id === correction[1] && replacement !== '') {
          goal = { ...source, kind: 'correction', text: replacement, supersedes: goal }
        }
      } else if (taskGoal !== null) {
        goal = { ...source, kind: 'goal', text: taskGoal[1].trim() }
      } else if (prohibition.test(line) && !uncertain.test(line)) {
        // Literal owner pins are separate; an uncertain natural line must
        // never become a certain ban in a handoff check or compaction recovery.
        items.set(id, { ...source, kind: 'ban', text: line })
      } else if (requirement !== null) {
        const [, status, step, information] = requirement
        const name = step.trim()
        const content = information.trim()
        if (name === '' || content === '') continue
        const key = JSON.stringify([name, content])
        if (status === '需要') requirements.set(key, { ...source, step: name, text: content })
        else requirements.delete(key)
      } else if (request.test(line)) {
        candidateGoal = { ...source, text: excerpt(line, 200) }
      }
    }
  }
  // Pins are a separate explicit control; only owned pin receipts may appear.
  const owned = session.inheritedEventCount ?? (session.header?.isSeeded ? session.seq : 0)
  for (const pin of pins) {
    // A continuously held pin may have a newer receipt than the paused text.
    if (Number.isSafeInteger(owned) && pin.seq >= Math.max(owned, first) &&
        (pin.seq <= through || scope?.filePins?.has(pin.seq))) {
      items.set(`p${pin.seq}`, { id: `p${pin.seq}`, seq: pin.seq, kind: 'ban', text: pin.text })
    }
  }
  if (goal !== null) items.set(goal.id, goal)
  return {
    facts,
    items: [...items.values()].sort((left, right) => priorities[left.kind] - priorities[right.kind] || right.seq - left.seq),
    candidateGoal: goal === null ? candidateGoal : null,
    requirements: [...requirements.values()],
  }
}

// The manual draft consumes the same current card as the panel. Source text is
// reference material, never a verified outcome or an execution grant.
export function handoffCardSections(card) {
  const safe = (row) => typeof row?.text === 'string' && row.text !== '' && !privateOrAuthority(row.text)
  const items = (card?.items ?? []).filter(safe)
  const facts = (card?.facts ?? []).filter(safe)
  const cite = (row) => `[${row.id}] ${row.text}${row.source?.id ? ' · 来源 ' + row.source.id : ''}${row.version ? ' · v' + row.version : ''}`
  const stated = (kind) => facts.filter(row => row.kind === kind && row.status === 'stated')
  const goal = items.find(row => row.kind === 'goal' || row.kind === 'correction')
  const naturalGoals = stated('goal')
  const objective = goal ?? (naturalGoals.length === 1 ? naturalGoals[0] : null)
  const constraints = new Map()
  for (const row of [...items.filter(row => row.kind === 'ban'), ...stated('constraint')]) {
    const key = row.text.replace(/[。.!！?？;；]+$/u, '')
    if (!constraints.has(key)) constraints.set(key, cite(row))
  }
  const pending = facts.filter(row => row.kind === 'pending' || row.status !== 'stated')
    .filter(row => row.kind !== 'decision')
    .map(row => `${row.status === 'withdrawn' ? '已撤回' : '待核验'}：${cite(row)}`)
  if (objective === null && naturalGoals.length > 1) {
    for (const row of naturalGoals) pending.push(`目标待确认：${cite(row)}`)
  }
  return {
    objective: objective ? cite(objective) : null,
    acceptance: stated('acceptance').map(cite),
    decisions: facts.filter(row => row.kind === 'decision').map(row =>
      `${row.status === 'stated' ? '用户陈述' : row.status === 'withdrawn' ? '已撤回' : '待核对'}：${cite(row)}`),
    constraints: [...constraints.values()],
    pending,
    nextSteps: (card?.requirements ?? []).filter(row => safe(row) && !privateOrAuthority(row.step))
      .map(row => `步骤 ${row.step} 待核验：${cite(row)}`),
  }
}

function excerpt(text, max) {
  const chars = Array.from(text)
  return chars.length <= max ? text : `${chars.slice(0, max).join('')}…`
}

function lookupLabel(item) {
  if (item.id.startsWith('m')) return '原话记录（不代表当前要求）'
  if (item.status === 'withdrawn') return '已撤回'
  if (item.status === 'candidate') return '待核对'
  if (item.kind === 'pending') return '待核验'
  if (item.status === 'stated') return '用户陈述'
  // Older explicit items span the owner's session, not just the active task.
  return '登记记录（请核对是否仍适用）'
}

function lookupLine(item, text) {
  return `[${item.id}] ${lookupLabel(item)}：${text}`
}

// Translate the lowercased match back to offsets in the original string.
// İ, for instance, can become two code points. Keep the source spelling.
function matchPreview(text, query, history) {
  const folded = text.toLowerCase()
  const index = folded.indexOf(query)
  if (index < 0) return null
  if (!history && (text.length <= 150 || (text.length <= 300 && Array.from(text).length <= 150))) {
    return text.replace(/\s+/gu, ' ')
  }
  let start = index
  let end = index + query.length
  if (folded.length !== text.length) {
    let offset = 0
    start = 0
    end = 0
    for (const char of text) {
      offset += char.toLowerCase().length
      end += char.length
      if (offset <= index) start = end
      if (offset >= index + query.length) break
    }
  }
  // Reserve room for the hit before choosing context on either side.
  const width = Math.max(0, 149 - Array.from(text.slice(start, end)).length)
  const left = Math.min(start, history ? 35 : 75, Math.floor(width / 2))
  start -= left
  end = Math.min(text.length, end + Math.min(history ? 55 : 149, width - left))
  if (start > 0 && /[\uDC00-\uDFFF]/u.test(text[start])) start--
  if (end < text.length && /[\uDC00-\uDFFF]/u.test(text[end])) end++
  const preview = (start > 0 ? '…' : '') + text.slice(start, end).replace(/\s+/gu, ' ') + (end < text.length ? '…' : '')
  return excerpt(preview, 150)
}

export function lookupSession(session, card, verb, input, pins = []) {
  // Only the owner's visible receipts can match. Unpin addresses the complete
  // list, independently of panel order, filtering or the shortened preview.
  const position = (item) => pins.findIndex(pin =>
    item.id === `p${pin.seq}` && item.seq === pin.seq && item.text === pin.text) + 1
  const cardItems = [...card.items, ...card.requirements, ...(card.facts ?? [])]
  if (card.candidateGoal !== null) cardItems.push({ ...card.candidateGoal, status: 'candidate' })
  if (verb === 'read') {
    const entry = cardItems.find((item) => item.id === input)
    if (entry) {
      const line = lookupLine(entry, excerpt(entry.text, 4000))
      const n = position(entry)
      return success(n ? line + `\n当前取消序号 ${n}。确认要取消这一条时用 /guard unpin ${n}。列表有变请重查。` : line)
    }
    const match = /^m(\d+)$/u.exec(input)
    if (match !== null) {
      const seq = Number(match[1])
      const first = session.inheritedEventCount ?? (session.header?.isSeeded ? session.seq : 0)
      if (seq >= first && seq < session.seq && typeof session.eventAt === 'function') {
        const event = session.eventAt(seq)
        const text = event === undefined ? '' : userText(event)
        if (text !== '') return success(lookupLine({ id: `m${seq}` }, excerpt(text, 4000)))
      }
    }
    return failure('本会话没有可读的该项。用法：`/guard read <id>`')
  }
  if (input.length === 0 || input.length > 200) return failure('用法：`/guard find <1–200 字的文本>`')
  const query = input.toLowerCase()
  const results = []
  for (const item of cardItems) {
    const preview = matchPreview(item.text, query, false)
    if (preview !== null) results.push({ ...item, text: preview, position: position(item) })
    if (results.length === 12) break
  }
  const matches = []
  for (const event of ownEvents(session)) {
    if (results.some((row) => row.seq === event.seq)) continue
    const text = matchPreview(userText(event), query, true)
    if (text === null) continue
    matches.push({ id: `m${event.seq}`, text })
    if (matches.length > 12) matches.shift()
  }
  const rows = [...results, ...matches.reverse()].slice(0, 12)
  return success(rows.length === 0 ? '本会话没有匹配项。' :
    rows.map((item) => lookupLine(item, item.text) + (item.position
      ? ` · 当前取消序号 ${item.position}，请先用 /guard read ${item.id} 核对` : '')).join('\n'))
}
