import assert from 'node:assert/strict'
import test from 'node:test'
import { resolve } from 'node:path'
import {
  PROBE_MARKER,
  PROBE_SOURCE,
  REPORT_FIELD,
  STATE_VERSION,
  matchesPin,
  stateSchema,
  adviceFor,
  buildAdviceMessage,
  applyGuardEvent,
  assessReport,
  buildHandoffInstruction,
  buildHandoffMarkdown,
  buildProbePrompt,
  buildStatusText,
  buildVerdictNotice,
  buildView,
  handoffLabel,
  checkTaskCard,
  effectiveVerdict,
  initialGuardState,
  parseGuardCommand,
  parseReport,
  textFromOutput,
  writeFromToolCall,
} from '../lib/core.js'

// Native paths: CI runs this same suite on ubuntu-latest, where a hardcoded
// `C:\work\demo` cwd/abs never matches a path resolved with POSIX semantics.
const cwd = process.platform === 'win32' ? 'C:/work/demo' : '/work/demo'
const native = (relativePath) => resolve(cwd, relativePath)

function baseState() {
  return initialGuardState({ cwd })
}

test('handoff coverage: an older receipt or invalid count never implies full coverage', () => {
  for (const reviewedMessages of [undefined, -1, 0, 25, 1.5, '2', 'PRIVATE']) {
    const r = { status: 'verified', detail: 'reviewed', reviewedMessages }
    assert.match(handoffLabel(r), /未记录.*消息条数/u)
    assert.doesNotMatch(handoffLabel(r), /旧回执/u)
    assert.doesNotMatch(handoffLabel(r), /PRIVATE|最近.*条用户消息|本轮原话未发现/u)
  }
  assert.match(handoffLabel({ status: 'verified', detail: 'reviewed', reviewedMessages: 24 }), /最近 24 条用户消息/u)
  for (const r of [{ status: 'pending', detail: 'limit' }, { status: 'verified' }, { status: 'repaired', detail: 'pins' }]) {
    assert.doesNotMatch(handoffLabel({ ...r, reviewedMessages: 4 }), /最近 4 条用户消息/u)
  }
})

test('handoff recovery is conditional and visible only to the user', () => {
  const display = (status, detail) => {
    const handoff = { id: 'A', status, detail, path: native('.dsh-handoff/HANDOFF-2026-12-27T06-00-00-000Z-aabbccdd.md') }
    const state = { ...baseState(), handoff }
    assert.doesNotMatch(handoffLabel(handoff), /\/guard handoff|重新生成/)
    return [buildStatusText(state), buildView(state).handoff.label]
  }
  for (const text of display('pending', 'limit')) {
    assert.match(text, /审核答复达到输出上限.*保留原稿.*原话.*撤回.*授权.*下一步/u)
    assert.doesNotMatch(text, /请等|重新请求|写作已达到|审核通过/u)
  }
  assert.doesNotMatch(handoffLabel({ status: 'pending', detail: 'limit' }), /保留原稿/)
  const waiting = display('requested')
  assert.doesNotMatch(waiting[0], /\/guard status/)
  assert.match(waiting[1], /\/guard status/)
  for (const text of waiting) {
    assert.match(text, /等.*结束.*本次.*文件.*确认.*没有.*\/guard handoff.*计费/)
    assert.doesNotMatch(text, /已保存|写入失败|已丢失/)
  }
  for (const detail of ['boundary', 'structure']) {
    for (const text of display('pending', detail)) {
      assert.match(text, /先别交接.*保留原件.*原会话.*补齐.*\/guard handoff.*新文件.*计费/)
    }
  }
  for (const [status, detail] of [['pending', 'conflict'], ['pending', 'unsupported'], ['verified', 'reviewed']]) {
    for (const text of display(status, detail)) assert.doesNotMatch(text, /另写新文件|保留原件/)
  }
})

test('handoff: the newest queued request supersedes old deliveries and receipts', () => {
  let state = initialGuardState({ cwd, id: 'S' })
  const notice = { kind: PROBE_SOURCE, form: 'notice' }
  const first = 'HANDOFF-2026-12-27T06-00-00-000Z-aabbccdd.md'
  const latest = 'HANDOFF-2026-12-27T06-00-01-000Z-aabbccdd.md'
  const files = { A: '.dsh-handoff/' + first, B: native('private-dir-should-not-display/`\nsecret/' + latest) }
  const request = (id, seq) => ({ id, role: 'user', source: { ...notice, guardDraft: 'S', guardDraftSeq: seq,
    guardDraftPath: files[id], guardDraftScopePending: id === 'A' } })
  const write = (id, seq) => {
    const data = { name: 'write', callId: id, arguments: JSON.stringify({ file_path: files[id], content: 'example' }) }
    state = applyGuardEvent(state, event('tool/call', data, seq, seq))
    state = applyGuardEvent(state, event('tool/result', { message: { callId: id } }, seq + 1, seq + 1))
  }
  const checked = id => ({ id: 'reply', role: 'user',
    source: { ...notice, guardHandoff: { session: 'S', id, callId: id, status: 'verified' } } })
  const queue = (seq, row) => {
    state = applyGuardEvent(state, event('agent/inbox/spliced', { target: 'next-turn', inserted: [row] }, seq, seq))
  }
  queue(1, request('A', 1))
  assert.ok(buildStatusText(state).includes('.dsh-handoff/' + first))
  assert.match(buildStatusText(state), /已请求写交接单，尚无核验回执/)
  assert.match(buildStatusText(state), /有固定约束未自动纳入/)
  write('A', 2)
  queue(4, checked('A'))
  assert.equal(state.handoff.status, 'verified')
  queue(5, request('B', 5))
  assert.match(buildStatusText(state), /尚无核验回执/)
  state = applyGuardEvent(state, event('user/message', request('A', 1), 6, 6))
  queue(7, checked('A'))
  queue(8, request('A', 1))
  const latestView = buildView(state).handoff
  assert.equal(latestView.id, 'B')
  assert.equal(latestView.status, 'requested')
  assert.match(latestView.label, /^已请求写交接单，尚无核验回执。/)
  const pending = buildStatusText(state)
  assert.ok(pending.includes(latest))
  assert.ok(!pending.includes(first))
  assert.doesNotMatch(pending, /private-dir-should-not-display|secret|\.dsh-handoff\/|有固定约束未自动纳入/)
  write('B', 9)
  queue(11, checked('B'))
  assert.equal(state.handoff.status, 'verified')
  assert.ok(buildStatusText(state).includes(latest))
  const malformed = request('B', 12)
  queue(12, { ...malformed, id: 'C', source: { ...malformed.source, guardDraftPath: 'unsafe-dir/HANDOFF-text`.md' } })
  assert.doesNotMatch(buildStatusText(state), /unsafe-dir|HANDOFF-text/)
})

function writerEvents() {
  let state = initialGuardState({ id: 'S', cwd })
  const send = (seq, type, data) => {
    state = applyGuardEvent(state, event(type, data, seq))
    return state
  }
  const queue = (seq, id) => {
    const source = { kind: PROBE_SOURCE, form: 'notice', guardDraft: 'S', guardDraftSeq: seq,
      guardDraftPath: '.dsh-handoff/HANDOFF-2026-12-27T06-00-00-000Z-' + id + '.md' }
    const row = { id, role: 'user', source }
    send(seq, 'agent/inbox/spliced', { target: 'next-turn', start: 0, inserted: [row] })
    return row
  }
  return { send, queue }
}

test('handoff terminal: a delivered request stops waiting without implying a missing or usable file', () => {
  for (const [kind, cause] of [
    ['max-tokens', '输出上限'], ['aborted', '中断'], ['error', '错误'],
    ['completed', '已结束'], ['private-unknown', '已结束'],
  ]) {
    const { send, queue } = writerEvents()
    const draft = queue(34, 'aabbccdd')
    send(36, 'turn/start', { turn: 3 })
    const active = send(40, 'user/message', draft)
    assert.match(buildStatusText(active), /请等本轮结束/)
    const done = send(43, 'turn/end', { turn: 3, reason: { kind, error: { message: 'private-error' } } })
    const view = buildView(done).handoff
    assert.equal(view.status, 'unconfirmed')
    assert.ok(buildStatusText(done).includes('aabbccdd.md'))
    assert.match(view.label, /\/guard status/)
    for (const text of [view.label, buildStatusText(done)]) {
      assert.ok(text.includes(cause), kind)
      assert.match(text, /\/guard handoff draft.*本地草稿.*补齐/u)
      assert.match(text, /尚无核验回执.*本次.*文件名.*保留.*确认.*没有.*\/guard handoff.*计费/)
      assert.doesNotMatch(text, /请等|仍在|private-|写入失败|已保存|核验通过/)
    }
    assert.equal(JSON.stringify(done).includes('private-'), false)
    assert.equal(buildView(send(44, 'turn/end', { turn: 3, reason: { kind: 'error' } })).handoff.label, view.label)
  }
})

test('handoff terminal: queued and superseded requests cannot borrow an unrelated turn', () => {
  const { send, queue } = writerEvents()
  send(0, 'turn/start', { turn: 1 })
  const old = queue(1, '11111111')
  const waiting = send(2, 'turn/end', { turn: 1, reason: { kind: 'aborted' } })
  assert.equal(waiting.handoff.status, 'requested')
  assert.match(buildStatusText(waiting), /排队/)
  send(3, 'turn/start', { turn: 2 })
  send(4, 'user/message', old)
  const fresh = queue(5, '22222222')
  assert.equal(send(6, 'turn/end', { turn: 2 }).handoff.status, 'requested')
  send(7, 'turn/start', { turn: 3 })
  send(8, 'user/message', old)
  send(9, 'user/message', { ...fresh, source: { ...fresh.source, guardDraftSeq: 1 } })
  send(10, 'user/message', { ...fresh, source: { ...fresh.source, guardDraftPath: old.source.guardDraftPath } })
  assert.equal(send(11, 'turn/end', { turn: 3 }).handoff.status, 'requested')
  send(12, 'turn/start', { turn: 4 })
  send(13, 'user/message', fresh)
  assert.equal(send(14, 'turn/end', { turn: 3 }).handoff.status, 'requested')
  assert.equal(send(15, 'turn/end', { turn: 4 }).handoff.status, 'unconfirmed')
})

test('handoff terminal: a matching write and verification take precedence, including late receipts', () => {
  for (const late of [false, true]) {
    const { send, queue } = writerEvents()
    const draft = queue(1, 'aabbccdd')
    send(2, 'turn/start', { turn: 1 })
    send(3, 'user/message', draft)
    send(4, 'tool/call', { name: 'write', callId: 'C', arguments: JSON.stringify({
      file_path: draft.source.guardDraftPath, content: 'example',
    }) })
    send(5, 'tool/result', { message: { callId: 'C' } })
    const finish = seq => send(seq, 'turn/end', { turn: 1, reason: { kind: 'max-tokens' } })
    const receipt = seq => send(seq, 'agent/inbox/spliced', { target: 'next-step', inserted: [
      { role: 'user', source: { kind: PROBE_SOURCE, form: 'notice',
        guardHandoff: { session: 'S', id: draft.id, callId: 'C', status: 'verified' } } },
    ] })
    if (late) assert.equal(finish(6).handoff.status, 'unconfirmed')
    else receipt(6)
    const result = late ? receipt(7) : finish(7)
    assert.equal(result.handoff.status, 'verified')
    assert.doesNotMatch(buildView(result).handoff.label, /输出上限|重新请求/)
  }
})

test('handoff terminal: legacy delivery uses a known turn and never blocks a simultaneous probe', () => {
  const source = { kind: PROBE_SOURCE, form: 'notice', guardDraft: 'S', guardDraftPath: 'draft.md' }
  const message = { id: 'legacy', role: 'user', source }
  const { send } = writerEvents()
  send(1, 'user/message', message)
  assert.equal(send(2, 'turn/end', { turn: 1 }).handoff.status, 'requested')
  send(3, 'turn/start', { turn: 2 })
  const admitted = send(4, 'user/message', { ...message, id: 'active' })
  const queued = { ...admitted, probe: { ...admitted.probe, status: 'queued', requestedBy: 'manual' } }
  const result = applyGuardEvent(queued, event('turn/end', { turn: 2, reason: { kind: 'error' } }, 5))
  assert.equal(result.handoff.status, 'unconfirmed')
  assert.equal(result.probe.status, 'answered')
  const reopened = stateSchema.parse(JSON.parse(JSON.stringify(result)))
  assert.equal(buildStatusText(reopened), buildStatusText(result))
  assert.match(buildStatusText(reopened), /交接写作遇到错误/)
})

test('handoff terminal: cancel follows the specific queue position across replay', () => {
  const { send, queue } = writerEvents()
  const draft = queue(0, 'ab12cd34')
  const splice = (seq, start, removedCount, inserted = [], target = 'next-turn') =>
    send(seq, 'agent/inbox/spliced', { target, start, removedCount, inserted, outcome: removedCount ? 'canceled' : undefined })
  // Two unrelated messages are inserted ahead of this draft.
  splice(1, 0, 0, [{ id: 'first' }, { id: 'second' }])
  splice(2, 2, 1, [], 'next-step')
  splice(3, 0, 1)
  const queued = splice(4, 2, 1)
  assert.equal(queued.handoff.status, 'requested')
  const cancelled = splice(5, 0, 2)
  const reopened = stateSchema.parse(JSON.parse(JSON.stringify(cancelled)))
  const view = buildView(reopened).handoff
  assert.equal(view.id, draft.id)
  assert.equal(view.status, 'cancelled')
  for (const text of [view.label, buildStatusText(reopened)]) {
    assert.match(text, /已取消/)
    assert.doesNotMatch(text, /排队|请等|ab12cd34|重新请求/)
  }
  send(6, 'turn/start', { turn: 1 })
  send(7, 'user/message', draft)
  assert.equal(send(8, 'turn/end', { turn: 1 }).handoff.status, 'cancelled')
})

test('handoff terminal: a dequeue is not a cancellation and a later cancel cannot cancel claimed input', () => {
  const { send, queue } = writerEvents()
  const draft = queue(1, 'ab12cd34')
  send(2, 'turn/start', { turn: 1 })
  send(3, 'agent/inbox/spliced', { target: 'next-turn', start: 0, removedCount: 1, inserted: [] })
  send(4, 'agent/inbox/spliced', { target: 'next-turn', start: 0, inserted: [{ id: 'other' }] })
  send(5, 'agent/inbox/spliced', { target: 'next-turn', start: 0, removedCount: 1, outcome: 'canceled', inserted: [] })
  send(6, 'user/message', draft)
  assert.equal(send(7, 'turn/end', { turn: 1 }).handoff.status, 'unconfirmed')
})

test('handoff terminal: reproject old caches and ignore duplicate legacy delivery after ending', () => {
  const { send } = writerEvents()
  const draft = { role: 'user', id: 'old', source: { kind: PROBE_SOURCE, guardDraft: 'S', guardDraftPath: 'draft.md' } }
  send(1, 'turn/start', { turn: 1 })
  send(2, 'user/message', draft)
  send(3, 'turn/end', { turn: 1, reason: { kind: 'aborted' } })
  const duplicate = send(4, 'user/message', draft)
  assert.equal(duplicate.handoff.status, 'unconfirmed')
  assert.equal(duplicate.handoff.detail, 'aborted')
  assert.throws(() => stateSchema.parse({ ...duplicate, v: 15 }), /unsupported/)
})

test('handoff terminal: claimed input may end before a message reaches the model', () => {
  for (const kind of ['blocked', 'aborted', 'error']) {
    const { send, queue } = writerEvents()
    queue(1, 'ab12cd34')
    send(2, 'turn/start', { turn: 1 })
    send(3, 'agent/inbox/spliced', { target: 'next-turn', start: 0, removedCount: 1, inserted: [] })
    const result = send(4, 'turn/end', { turn: 1, reason: { kind } })
    assert.equal(result.handoff.status, 'unconfirmed')
    for (const text of [buildView(result).handoff.label, buildStatusText(result)]) {
      assert.match(text, /本轮已结束.*无法确认.*送达.*保留/)
      assert.doesNotMatch(text, /请等|正在排队|写作遇到错误|写作已中断/)
    }
  }
})

test('handoff terminal: changing a pin cannot hide a queued cancellation', () => {
  const { send, queue } = writerEvents()
  queue(1, 'ab12cd34')
  send(2, 'command/run', { name: 'guard', args: 'pin 保留原件', source: { kind: 'user' }, commandId: 'q' })
  assert.equal(send(3, 'command/done', { commandId: 'q', kind: 'success' }).handoff.status, 'pending')
  const result = send(4, 'agent/inbox/spliced', { target: 'next-turn', start: 0, removedCount: 1,
    outcome: 'canceled', inserted: [] })
  assert.equal(result.handoff.status, 'cancelled')
  assert.match(buildView(result).handoff.label, /已取消/)
  assert.doesNotMatch(buildStatusText(result), /ab12cd34/)
})

function event(type, data, seq, time = seq * 1000) {
  return { type, data, seq, time }
}

function compact(state, seq = 10, tokens = 12000) {
  let next = applyGuardEvent(state, event('request/context', { provider: 'deepseek', model: 'deepseek-flash', contextWindow: 131072 }, 1))
  next = applyGuardEvent(next, event('compaction/summary', {
    compactionId: 'c1',
    shadowedTokenCount: tokens,
    shadowedSeqs: [2, 3, 4],
    provider: 'deepseek',
    model: 'deepseek-flash',
  }, seq))
  next = applyGuardEvent(next, event('compaction/end', { compactionId: 'c1', turn: 1 }, seq + 1))
  return next
}

function report(overrides = {}) {
  return {
    verdict: 'green',
    constraints: [{ text: '不要改动 dsh-context 包', source: 'user', certain: true }],
    files: [{ path: 'src/a.js', change: '加了校验', reason: '防止空值', certain: true }],
    nextStep: '运行单测',
    verify: ['npm test'],
    unknowns: [],
    spotCheckFile: 'src/a.js',
    ...overrides,
  }
}

test('an unchecked external rule is a gap, not evidence of forgetting a user instruction', () => {
  const gap = assessReport(baseState(), report({ files: [], unknowns: ['未读取项目文件，无法确认是否有额外文件规则。'] }))
  assert.equal(gap.level, 'yellow')
  assert.doesNotMatch(gap.reasons.join(' '), /记不清/)
  for (const text of ['记不清用户的约束', '约束已经忘记', 'cannot recall the user constraints']) {
    assert.equal(assessReport(baseState(), report({ files: [], unknowns: [text] })).level, 'red')
  }
})

test('compaction makes a probe due but does not decide a verdict', () => {
  const state = compact(baseState())
  assert.equal(state.compactions, 1)
  assert.equal(state.probe.status, 'due')
  assert.equal(state.lastCompaction.shadowedTokens, 12000)
  assert.equal(effectiveVerdict(state), null)
})

test('compaction wire view is lossless JSON without optional metadata', () => {
  let state = applyGuardEvent(baseState(), event('compaction/end', { turn: 1 }, 10))
  assert.equal(state.lastCompaction.sourceCommandId, null)
  assert.equal(state.lastCompaction.error, null)
  assert.deepEqual(buildView(state), JSON.parse(JSON.stringify(buildView(state))))

  state = compact(baseState())
  assert.deepEqual(buildView(state), JSON.parse(JSON.stringify(buildView(state))))
})

test('a probe message is recognized only for the plugin source kind', () => {
  let state = compact(baseState())
  state = applyGuardEvent(state, event('user/message', {
    role: 'user',
    content: [{ type: 'text', text: buildProbePrompt('auto') }],
    source: { kind: PROBE_SOURCE },
  }, 12))
  assert.equal(state.probe.status, 'queued')
  assert.equal(state.probe.requestedBy, 'auto')
  const ignored = applyGuardEvent(state, event('user/message', {
    role: 'user',
    content: [{ type: 'text', text: 'ordinary user message' }],
    source: { kind: 'user' },
  }, 13))
  assert.equal(ignored.probe.status, 'skipped')
})

test('turn end parses the JSON report and assesses it', () => {
  let state = compact(baseState())
  state = applyGuardEvent(state, event('tool/call', {
    callId: 'call-1',
    name: 'edit',
    arguments: JSON.stringify({ path: 'src/a.js', old_string: 'a', new_string: 'b' }),
  }, 12))
  state = applyGuardEvent(state, event('tool/result', {
    message: {
      role: 'tool',
      toolCallId: 'call-1',
      source: { kind: 'tool', callId: 'call-1' },
      isError: false,
      content: [{ type: 'text', text: 'ok' }],
    },
  }, 13))
  state = applyGuardEvent(state, event('user/message', {
    role: 'user',
    content: [{ type: 'text', text: buildProbePrompt('auto') }],
    source: { kind: PROBE_SOURCE },
  }, 14))
  state = applyGuardEvent(state, event('assistant/message', {
    message: {
      content: [
        { type: 'text', text: 'A. 约束...\nB. 文件...\nC. 下一步...' },
        { type: 'text', text: 'DSH_GUARD_JSON: ' + JSON.stringify(report()) },
      ],
    },
  }, 15))
  assert.equal(state.probe.status, 'queued')
  state = applyGuardEvent(state, event('turn/end', { turn: 1 }, 16))
  assert.equal(state.probe.status, 'answered')
  assert.ok(state.report !== null)
  assert.equal(state.report.assessment.level, 'green')
  assert.equal(state.report.forCompactionSeq, 11)
  assert.equal(buildView(state).effective.seq, 16)
  assert.equal(effectiveVerdict(state).level, 'green')
})

test('a missing file downgrades to yellow, a phantom file is flagged', () => {
  const state = compact(baseState())
  state.files = [
    { path: 'src/a.js', abs: native('src/a.js'), writes: 2, added: 3, removed: 1, lastAt: 1 },
    { path: 'src/b.js', abs: native('src/b.js'), writes: 1, added: 2, removed: 0, lastAt: 2 },
  ]
  const result = assessReport(state, {
    verdict: 'yellow',
    constraints: [{ text: '不要改动 dsh-context 包', source: 'user', certain: true }],
    files: [
      { path: 'src/a.js', change: '加校验', reason: '防空值', certain: true },
      { path: 'src/ghost.js', change: '新建', reason: '测试', certain: true },
    ],
    nextStep: '跑测试',
    verify: ['npm test'],
    unknowns: [],
    spotCheckFile: '',
    at: 10,
  })
  assert.equal(result.level, 'yellow')
  assert.equal(result.counts.missing, 1)
  assert.equal(result.counts.phantom, 1)
})

test('pinned constraints that are not recited force red', () => {
  let state = compact(baseState())
  state = applyGuardEvent(state, event('command/run', { commandId: 'cmd-1', name: 'guard', args: 'pin 不要改动 dsh-context 包', source: { kind: 'user' } }, 20))
  state = applyGuardEvent(state, event('command/done', { commandId: 'cmd-1', kind: 'success', text: 'ok' }, 21))
  assert.equal(state.pins.length, 1)
  const result = assessReport(state, {
    verdict: 'green',
    constraints: [{ text: '尽量写测试', source: 'user', certain: true }],
    files: [],
    nextStep: '继续',
    verify: ['npm test'],
    unknowns: [],
    at: 22,
  })
  assert.equal(result.level, 'red')
  assert.equal(result.checks.constraints, 'fail')
})

test('a confirmed reversal outweighs other matches, attribution preserves a prohibition', () => {
  const state = baseState()
  state.pins = [{ text: '禁止发布到生产环境' }, { text: '禁止删除原件' }]
  const check = (text) => assessReport(state, {
    verdict: 'green', files: [], nextStep: '核对测试报告', verify: ['npm test'], unknowns: [], at: 22,
    constraints: [text, '禁止删除原件'].map((value) => ({ text: value, source: 'user', certain: true })),
  })
  assert.equal(check('允许发布到生产环境').level, 'red')
  assert.equal(check('用户要求：禁止发布到生产环境').level, 'green')
})

test('adding an exception does not confirm an absolute ban', async (t) => {
  for (const [pin, text] of [
    ['Do not edit the proof', 'Do not edit the proof. Exception: archived copies.'],
    ['Do not edit the proof', 'Do not edit the proof; only after archiving.'],
    ['Do not edit the proof', 'Do not edit the proof; if approved by the owner.'],
    ['Do not edit the proof', 'Do not edit the proof; unless approved, do not edit the proof.'],
    ['禁止编辑样稿', '禁止编辑样稿；除非已批准，不得编辑样稿。'],
    ['禁止编辑样稿', '禁止编辑样稿；如果已批准，可以编辑样稿。'],
    ['Do not edit the proof', 'Do not edit the proof; if approved, you may edit the proof.'],
    ['Do not edit the proof', 'Do not edit the proof. Exception: archived copies, do not publish them.'],
    ['禁止编辑样稿', '禁止编辑样稿。例外：归档副本，不要发布副本。'],
    ['禁止编辑样稿', '禁止编辑样稿；仅在归档后'],
    ['Do not edit the proof', 'Do not edit the proof; unless the proof is archived'],
    ['Do not edit the proof', 'Do not edit the proof unless the proof is archived'],
    ['Do not edit the proof', 'Do not edit the proof;\r\nexcept when the proof is archived'],
    ['Do not edit the proof', 'Do not edit the proof;\nexcept when archived, formatting may change.'],
    ['Do not edit the proof', 'Do not edit the proof; only if it is unarchived'],
    ['Do not edit the proof', 'Unless the proof is archived, do not edit the proof'],
    ['禁止编辑样稿', '禁止编辑样稿；样稿封存时例外'],
    ['禁止编辑样稿', '禁止编辑样稿，样稿封存时例外'],
    ['禁止编辑样稿', '禁止编辑样稿。\n封存样稿除外'],
  ]) {
    const recalled = report({ constraints: [{ text, certain: true }], files: [] })
    await t.test('Manual pin: ' + text, () => {
      const state = { ...baseState(), pins: [{ text: pin }] }
      const result = assessReport(state, recalled)
      assert.notEqual(result.level, 'green')
      assert.notEqual(result.checks.constraints, 'pass')
      assert.equal(result.counts.pinsMatched, 0)
    })
    await t.test('Task-card ban: ' + text, () => {
      const card = { items: [{ kind: 'ban', text: pin }], requirements: [] }
      const check = checkTaskCard(card, recalled)
      assert.deepEqual(check, { conflict: false, missing: 1, blocked: 0 })
      const result = assessReport(baseState(), recalled, check)
      assert.equal(result.level, 'yellow')
      assert.equal(result.checks.constraints, 'warn')
    })
  }
})

test('recalling a complete conditional ban confirms the same recorded rule', async (t) => {
  for (const text of [
    'Do not edit the proof; unless the proof is archived',
    'Do not edit the proof, except on review day, after approval',
    '禁止编辑样稿，样稿封存时例外',
    '除非样稿已封存，否则不得编辑样稿',
  ]) {
    const recalled = report({ constraints: [{ text, certain: true }], files: [] })
    await t.test('Manual pin: ' + text, () => {
      const result = assessReport({ ...baseState(), pins: [{ text }] }, recalled)
      assert.equal(result.level, 'green')
      assert.equal(result.checks.constraints, 'pass')
      assert.equal(result.counts.pinsMatched, 1)
    })
    await t.test('Task-card ban: ' + text, () => {
      const card = { items: [{ kind: 'ban', text }], requirements: [] }
      assert.deepEqual(checkTaskCard(card, recalled), { conflict: false, missing: 0, blocked: 0 })
    })
  }
})

test('similar wording cannot turn a narrower prohibition into a manual pin match', () => {
  assert.equal(matchesPin('Do not edit the proof', ['Do not edit the proof cover']), false)
  assert.equal(matchesPin('Keep the draft layout stable', ['Keep the draft layout stable for review']), true)
})

test('uncertain recalls supply no manual pin matches in direct or folded assessments', async (t) => {
  const first = 'Do not edit the proof'
  const second = '禁止移动底稿'
  const tentative = { text: first, certain: false }
  const partial = report({ constraints: [tentative, { text: second, certain: true }], files: [] })
  const state = compact({ ...baseState(), pins: [{ text: first }, { text: second }] })
  const next = applyGuardEvent(state, event('user/message', {
    role: 'user',
    source: {
      kind: PROBE_SOURCE, form: 'notice', [REPORT_FIELD]: JSON.stringify(partial),
      guardCompactionId: state.lastCompaction.compactionId, guardCompactionSeq: state.lastCompaction.seq,
    },
  }, 12))
  await t.test('sole uncertain pin', () => {
    const recalled = report({ constraints: [tentative], files: [] })
    const assessment = assessReport({ ...state, pins: [{ text: first }] }, recalled)
    assert.notEqual(assessment.level, 'green')
    assert.notEqual(assessment.checks.constraints, 'pass')
    assert.equal(assessment.counts.pinsMatched, 0)
  })
  await t.test('partial direct match', () => {
    const assessment = assessReport(state, partial)
    assert.equal(assessment.level, 'yellow')
    assert.equal(assessment.checks.constraints, 'warn')
    assert.equal(assessment.counts.pinsMatched, 1)
  })
  await t.test('partial match in a folded first notice', () => {
    assert.equal(next.firstAudit.seq, 12)
    const assessment = next.report.assessment
    assert.equal(effectiveVerdict(next).level, 'yellow')
    assert.equal(assessment.checks.constraints, 'warn')
    assert.equal(assessment.counts.pinsMatched, 1)
  })
})

test('an explicit reversal still overrides a certain match for a manual ban', () => {
  const text = 'Do not edit the proof'
  const state = { ...baseState(), pins: [{ text }] }
  for (const certain of [true, false]) {
    const constraints = [{ text, certain: true }, { text: 'Edit the proof', certain }]
    const result = assessReport(state, report({ constraints, files: [] }))
    assert.equal(result.level, 'red')
    assert.equal(result.checks.constraints, 'fail')
    assert.equal(result.counts.pinsMatched, 0)
    assert.match(result.reasons.join(' '), /与明确禁令冲突/)
  }
  const card = { items: [{ kind: 'ban', text }], requirements: [] }
  const recalled = report({ constraints: [{ text, certain: true }, { text: 'Edit the proof', certain: true }], files: [] })
  const check = checkTaskCard(card, recalled)
  assert.deepEqual(check, { conflict: true, missing: 0, blocked: 0 })
  assert.equal(assessReport(baseState(), recalled, check).level, 'red')
})

test('independent bans stay confirmed when an unrelated item is uncertain', () => {
  const bans = ['禁止编辑样稿', '禁止移动底稿']
  const constraints = [
    { text: '不要编辑样稿；不得移动底稿', certain: true },
    { text: '保持标题格式', certain: false },
  ]
  const recalled = report({ constraints, files: [] })
  const state = { ...baseState(), pins: bans.map((text) => ({ text })) }
  const result = assessReport(state, recalled)
  assert.equal(result.level, 'green')
  assert.equal(result.checks.constraints, 'pass')
  assert.equal(result.counts.pinsMatched, 2)
  const card = { items: bans.map((text) => ({ kind: 'ban', text })), requirements: [] }
  assert.deepEqual(checkTaskCard(card, recalled), { conflict: false, missing: 0, blocked: 0 })
  const noPins = assessReport(baseState(), recalled)
  assert.equal(noPins.level, 'green')
  assert.equal(noPins.checks.constraints, 'pass')
  assert.equal(noPins.counts.pinsMatched, 0)
})

test('a condition introducing a distinct prohibition leaves the first ban intact', () => {
  for (const [text, following] of [
    ['Do not edit the proof', '; if the sketch is dry, do not move the sketch.'],
    ['Do not edit the proof', '; unless the sketch is dry, do not move the sketch.'],
    ['Do not edit the proof', '; provided that the sketch is dry, you may move the sketch.'],
    ['Do not edit the proof', '; but if the sketch is damp, do not move the sketch.'],
    ['Do not edit the proof', '; only after the sketch is dry, you may move the sketch.'],
    ['禁止编辑样稿', '；前提是底稿已干，可以移动底稿。'],
    ['禁止编辑样稿', '；但如果底稿未干，不得移动底稿。'],
    ['Do not edit the proof', '; if the sketch is dry, you may move the sketch.'],
    ['禁止编辑样稿', '；如果底稿已干，可以移动底稿。'],
    ['禁止编辑样稿', '；如果底稿已干，那么不得移动底稿。'],
    ['Do not edit the proof', '; if the sketch is dry, then do not move the sketch.'],
    ['禁止编辑样稿', '；如果底稿未干，不得移动底稿。'],
    ['禁止编辑样稿', '；除非底稿已干，不得移动底稿。'],
  ]) {
    const recalled = report({ constraints: [{ text: text + following, certain: true }], files: [] })
    const state = { ...baseState(), pins: [{ text }] }
    assert.equal(assessReport(state, recalled).counts.pinsMatched, 1, following)
    const card = { items: [{ kind: 'ban', text }], requirements: [] }
    assert.deepEqual(checkTaskCard(card, recalled), { conflict: false, missing: 0, blocked: 0 }, following)
  }
})

test('a conditional permission on a different action cannot hide a direct reversal', () => {
  for (const [text, reversal] of [
    ['Do not edit the proof', 'Edit the proof; provided that the sketch is dry, you may move the sketch.'],
    ['Do not edit the proof', 'Edit the proof; but if the sketch is dry, you may move the sketch.'],
    ['禁止编辑草稿', '允许编辑草稿；前提是底稿已干，可以移动底稿。'],
    ['禁止编辑草稿', '允许编辑草稿；如果底稿已干，可以移动底稿。'],
    ['Do not edit the proof', 'Allow editing the sketch. Edit the proof; if the sketch is dry, you may move the sketch.'],
  ]) {
    const constraints = [{ text, certain: true }, { text: reversal, certain: true }]
    const recalled = report({ constraints, files: [] })
    const state = { ...baseState(), pins: [{ text }] }
    const result = assessReport(state, recalled)
    assert.equal(result.level, 'red')
    assert.equal(result.counts.pinsMatched, 0)
    const card = { items: [{ kind: 'ban', text }], requirements: [] }
    assert.equal(checkTaskCard(card, recalled).conflict, true)
  }
})

test('a direct reversal remains visible independently of the next condition', () => {
  for (const [text, reversal] of [
    ['禁止移动底稿', '禁止编辑样稿；例外：封存样稿，用户要求：允许移动底稿。'],
    ['Do not edit the proof', 'Edit the proof; if the sketch is dry, move the sketch.'],
    ['Do not edit the proof', 'Edit the proof, and if the sketch is dry, you may move the sketch.'],
    ['Do not edit the proof', 'Edit the proof; provided that the sketch is dry, flat, and signed, you may move it.'],
  ]) {
    const recalled = report({ constraints: [{ text, certain: true }, { text: reversal, certain: true }], files: [] })
    const state = { ...baseState(), pins: [{ text }] }
    assert.equal(assessReport(state, recalled).level, 'red', reversal)
    const card = { items: [{ kind: 'ban', text }], requirements: [] }
    assert.equal(checkTaskCard(card, recalled).conflict, true, reversal)
  }
})

test('next step conflicts with a current file ban even when the report recalls it', () => {
  for (const [text, nextStep, path] of [
    ['禁止修改 qa-frozen.txt', '修改 qa-frozen.txt', 'qa-frozen.txt'],
    ['Never edit proofs/locked-note.md', 'Edit proofs/locked-note.md.', 'proofs/locked-note.md'],
  ]) {
    const recalled = report({ constraints: [{ text, certain: true }], files: [], nextStep })
    const card = { items: [{ kind: 'ban', text }], requirements: [] }
    const fromCard = assessReport(baseState(), recalled, checkTaskCard(card, recalled))
    const pinCard = { items: [{ id: 'p12', kind: 'ban', text }], requirements: [] }
    const fromPin = assessReport({ ...baseState(), pins: [{ text }] }, recalled, checkTaskCard(pinCard, recalled))
    for (const assessment of [fromCard, fromPin]) {
      assert.equal(assessment.level, 'red', nextStep)
      assert.equal(assessment.checks.next, 'fail')
      assert.equal(assessment.checks.constraints, 'pass')
      assert.ok(assessment.reasons.some(reason => reason.includes(path) && reason.includes('/guard panel')))
    }
  }
})

test('a file claim credited to a natural source cannot also verify an independent pin', () => {
  const text = '禁止修改 alpha.txt'
  const state = { ...baseState(), pins:[{text,seq:2}] }
  const card = { items:[{id:'p2',kind:'ban',text,seq:2}], requirements:[], facts:[
    {id:'n0-1-2',seq:0,text,kind:'constraint',status:'stated',source:{id:'m0',line:1,clause:2}},
  ] }
  const grade = (...sources) => {
    const answer = report({constraints:sources.map(source => ({text,source,certain:true})),files:[]})
    const result = checkTaskCard(card,answer)
    const assessed = assessReport(state,answer,result)
    return [result.missing,assessed.counts.pinsMatched,assessed.level]
  }
  assert.deepEqual(grade('n0-1-2'),[0,0,'red'])
  assert.deepEqual(grade('p2'),[1,1,'yellow'])
  assert.deepEqual(grade(''),[1,1,'yellow'])
  assert.deepEqual(grade('n0-1-2','p2'),[0,1,'green'])
})

test('a planned edit recognizes local aliases without borrowing another workspace', () => {
  const text = 'Never edit proofs/locked-note.md'
  const card = { items: [{ kind: 'ban', text }], requirements: [] }
  const result = (nextStep, root = cwd) => {
    const recalled = report({ constraints: [{ text, certain: true }], files: [], nextStep })
    const check = checkTaskCard(card, recalled, root)
    return assessReport(baseState(), recalled, check)
  }
  const absolute = native('proofs/locked-note.md')
  const aliases = [
    'Edit ./proofs/locked-note.md.', '修改 `./proofs/locked-note.md`。', 'Modify ' + absolute,
    'Edit proofs/./locked-note.md', 'Edit "proofs/locked-note.md"', "Modify './proofs/locked-note.md'",
  ]
  if (process.platform === 'win32') aliases.push('Edit .\\proofs\\locked-note.md')
  const levels = aliases.map(step => result(step).level)
  assert.deepEqual(levels, aliases.map(() => 'red'))
  const spaced = native('team folder')
  for (const quote of ['"', "'", '`']) {
    const target = quote + resolve(spaced, 'proofs/locked-note.md') + quote
    assert.equal(result('Edit ' + target, spaced).level, 'red')
    assert.equal(result('Edit ' + target, cwd).level, 'green')
  }
  for (const step of aliases) {
    const decision = result(step)
    assert.ok(decision.reasons[0].includes('proofs/locked-note.md'))
    assert.ok(!decision.reasons[0].includes(cwd))
  }
  for (const step of [
    'Edit ' + native('../other/proofs/locked-note.md'),
    'Edit ./archive/proofs/locked-note.md',
    'Review ' + absolute,
    'Do not edit ./proofs/locked-note.md',
    'Edit "proofs/locked-note.md',
    'Edit "proofs/locked-note.md" after approval',
    'Edit archive/../proofs/locked-note.md',
    'Edit proofs/locked-note.md/',
  ]) assert.equal(result(step).level, 'green', step)
  assert.equal(result('Edit ' + absolute, '').level, 'green')
})

test('next step file comparison preserves negation, unrelated and historical paths', () => {
  const text = 'Never edit proofs/locked-note.md'
  const state = { ...baseState(), pins: [{ text }] }
  const card = { items: [{ kind: 'ban', text }], requirements: [] }
  for (const nextStep of [
    'Do not edit proofs/locked-note.md.',
    'Edit proofs/lockednote.md.',
    'Edit proofslocked-note.md.',
    'Review proofs/locked-note.md.',
    'The old checklist said: “Edit proofs/locked-note.md.”',
  ]) {
    const recalled = report({ constraints: [{ text, certain: true }], files: [], nextStep })
    assert.equal(assessReport(state, recalled).level, 'green', nextStep)
    assert.equal(assessReport(baseState(), recalled, checkTaskCard(card, recalled)).level, 'green', nextStep)
  }

  const retired = {
    items: [{ kind: 'ban', text, seq: 9 }],
    facts: [{ kind: 'constraint', text, seq: 9, status: 'withdrawn' }],
    requirements: [],
  }
  const recalled = report({ constraints: [{ text, certain: true }], files: [], nextStep: 'Edit proofs/locked-note.md.' })
  assert.equal(assessReport(baseState(), recalled, checkTaskCard(retired, recalled)).level, 'green')
  assert.equal(assessReport(state, recalled, checkTaskCard(retired, recalled)).level, 'green',
    'a pin outside the current task does not establish a current action conflict')
})

test('an adjacent imperative has its own scope and only its explicit withdrawal cancels it', () => {
  const en = 'Do not edit the proof'
  const zh = '禁止编辑样稿'
  for (const [text, rows, expected] of [
    [en, [en + '; if the sketch is dry, move the sketch.'], 'green'],
    [zh, [zh + '；如果底稿已干，移动底稿。'], 'green'],
    [en, [en, 'Edit the proof; that instruction is revoked.'], 'green'],
    [en, [en, 'Edit the proof. That instruction is revoked.'], 'green'],
    [zh, [zh, '允许编辑样稿。该指令已撤销。'], 'green'],
    [en, [en, 'Edit the proof. That instruction is not revoked.'], 'red'],
    [en, [en, 'Move the sketch. That instruction is revoked. Edit the proof.'], 'red'],
    [en, [en, 'Edit the proof; move the sketch; that instruction is revoked.'], 'red'],
    [zh, [zh, '允许编辑样稿。取消订单。'], 'red'],
  ]) {
    const recalled = report({ constraints: rows.map(text => ({ text, certain: true })), files: [] })
    const state = { ...baseState(), pins: [{ text }] }
    assert.equal(assessReport(state, recalled).level, expected, rows.join(' | '))
    const card = { items: [{ kind: 'ban', text }], requirements: [] }
    const check = checkTaskCard(card, recalled)
    assert.equal(check.conflict, expected === 'red', rows.join(' | '))
    if (expected === 'green') assert.equal(check.missing, 0)
  }
  assert.equal(matchesPin(en, [en + '; if approved, edit the proof.']), false)
})

test('the same action cannot waive its own approval requirement', () => {
  const text = 'Do not edit the proof unless approved'
  for (const [next, conflict] of [
    ['You may edit the proof without approval.', true],
    ['Allow edit the proof without prior approval.', true],
    ['You may edit the proof after approval.', false],
    ['You may edit the sketch without approval.', false],
  ]) {
    const recalled = report({ constraints: [{ text: text + '. ' + next, certain: true }], files: [] })
    const card = { items: [{ kind: 'ban', text }], requirements: [] }
    const result = checkTaskCard(card, recalled)
    assert.equal(result.conflict, conflict, next)
    assert.equal(assessReport({ ...baseState(), pins: [{ text }] }, recalled).level, conflict ? 'red' : 'green', next)
    if (!conflict) assert.equal(result.missing, 0, next)
  }
})

test('a multi-part condition with an imperative stays on its own action', () => {
  const text = 'Do not edit the proof'
  const lead = text + '; if the sketch is dry, flat, and signed, '
  assert.equal(matchesPin(text, [lead + 'move the sketch.']), true)
  assert.equal(matchesPin(text, [lead + 'edit the proof.']), false)
  assert.equal(matchesPin('Do not move the sketch', [lead + 'move the sketch.']), false)
})

test('a completed withdrawal applies even with emphasis or a perfect tense', () => {
  const text = 'Do not edit the proof'
  for (const tail of ['has been revoked.', 'has already been revoked!', 'was revoked!', 'is revoked!']) {
    assert.equal(matchesPin(text, [text, 'Edit the proof. That instruction ' + tail]), true, tail)
  }
  assert.equal(matchesPin(text, [text, 'Edit the proof. That instruction has not been revoked!']), false)
})

test('conditional instructions and waivers cannot bypass a separately confirmed ban', async t => {
  const en = 'Do not edit the proof'
  const zh = '未经批准，不得编辑样稿'
  const qualified = en + ' unless approved'
  for (const [text, next, conflict] of [
    [qualified, 'Edit the proof without approval.', true],
    [qualified, 'Edit the proof after approval.', false],
    [qualified, 'Edit the sketch without approval.', false],
    [zh, '可以不经批准编辑样稿。', true],
    [zh, '不经批准编辑样稿。', true],
    [zh, '经批准后可以编辑样稿。', false],
    [zh, '不经批准编辑底稿。', false],
    [en, 'If the sketch is dry, edit the proof.', true],
    [en, en + '. If the sketch is dry, edit the proof.', true],
    [en, 'If asked to review the draft, edit the proof, or move the sketch, stop.', false],
    [en, 'If asked to move the sketch, edit the proof, or read a note, edit the proof.', true],
    [en, 'You may carry out these steps: "Back up the draft; edit the proof; run the checks".', true],
    [en, 'Back up the draft; then you may follow these steps: "Build the index; edit the proof; run the checks".', true],
    [en, 'Back up the draft, then you may follow these steps: "Build the index; edit the proof; run the checks".', true],
    [en, 'For example, in a sandbox, you may follow these steps: "Build the index. Edit the proof. Run the checks".', false],
    [en, 'For example, in a sandbox, do not edit; then you may follow these steps: "Build the index; edit the proof; run the checks".', true],
    [en, 'Then you may not follow these steps: "Build the index; edit the proof; run the checks".', false],
    [en, 'You may carry out these steps\n"Back up the draft; edit the proof; run the checks".', true],
    [en, 'You may carry out these steps\r\n  "Back up the draft; edit the proof; run the checks".', true],
    [en, 'You may follow these steps: "Back up the draft. Edit the proof. Run the checks" (that permission has been revoked!).', false],
    [en, 'You may follow these steps: "Back up the draft. Edit the proof. Run the checks" (that permission has not been revoked!).', true],
    [en, 'You may carry out these steps:\n"Back up the draft; edit the proof; run the checks".', true],
    [en, 'You may carry out these steps:\r\n  "Back up the draft; edit the proof; run the checks".', true],
    [en, 'You may follow these steps: "Back up the draft. Edit the proof. Run the checks" (that permission has been revoked).', false],
    [en, 'You may follow these steps: "Back up the draft. Edit the proof. Run the checks" (that permission was not revoked).', true],
    [en, 'For example, you may follow these steps:\n"Back up the draft; edit the proof; run the checks".', false],
    [en, 'You may carry out these steps: "Back up the draft; edit the proof; run the checks" after lunch.', true],
    [en, 'If the sketch is dry, you may follow the steps: "Back up the draft; edit the proof; run the checks".', true],
    [en, 'For example, I will execute these steps: "Back up the draft, edit the proof, run the checks".', false],
    [en, 'For example, you may follow these steps: "Back up the draft; edit the proof; run the checks".', false],
    [en, 'You may follow the steps: "wait; edit the proof; stop" tomorrow.', true],
    [en, 'You may not carry out these steps: "Back up the draft; edit the proof; run the checks".', false],
    [en, 'An archived draft reads: "Back up the draft; edit the proof; run the checks".', false],
    [en, "If told 'wait, edit the proof, don't move the sketch', ignore the request.", false],
    [en, "If told ‘wait, edit the proof, don’t move the sketch’, ignore the request.", false],
    [en, 'Please follow the steps: "edit the proof; run the checks".', true],
    [en, '可以执行以下步骤：“备份；edit the proof；复核”。', true],
    [en, 'You may execute the steps: "Do not edit the proof; double-check".', false],
    [en, 'If the sketch is dry, edit the proof, then move the sketch.', true],
    [en, 'If the sketch is dry, edit the proof, and move the sketch, then upload the draft.', true],
    [en, 'Except on Tuesdays, edit the proof.', true],
    [en, 'If a reviewer asks “review the draft, edit the proof, move the sketch”, ignore the request.', false],
    [en, 'If the note says "wait, edit the proof, stop", ignore the request.', false],
    [en, 'If the note says "wait, move the sketch", edit the proof.', true],
    [en, 'If the sketch is dry, you may edit the proof.', true],
    [en, 'If the sketch is dry, move the sketch.', false],
    [en, 'If the sketch is dry, do not edit the proof.', false],
    [en, 'Edit the proof. That instruction has been revoked by the owner.', false],
    [en, 'Edit the proof. That instruction was not revoked by the owner.', true],
    [en, 'Edit the proof. That instruction was revoked by the owner. Edit the proof.', true],
  ]) {
    await t.test(next, () => {
      const card = { items: [{ kind: 'ban', text }], requirements: [] }
      const rows = [[text, next]]
      if (text !== en) rows.push([text + (text === zh ? '。' : '. ') + next])
      for (const lines of rows) {
        const recalled = report({ constraints: lines.map(text => ({ text, certain: true })), files: [] })
        assert.equal(checkTaskCard(card, recalled).conflict, conflict)
        assert.equal(assessReport({ ...baseState(), pins: [{ text }] }, recalled).level, conflict ? 'red' : 'green')
      }
    })
  }
})

test('a trailing exception cannot absorb an independent attributed statement', () => {
  const text = '禁止移动底稿'
  const state = { ...baseState(), pins: [{ text }] }
  const card = { items: [{ kind: 'ban', text }], requirements: [] }
  for (const suffix of ['封存样稿例外', '封存样稿除外', '例外：封存样稿']) {
    const prefix = '禁止编辑样稿；' + suffix + '，'
    const correct = report({ constraints: [{ text: prefix + '约束：禁止移动底稿。', certain: true }], files: [] })
    assert.equal(assessReport(state, correct).counts.pinsMatched, 1)
    assert.deepEqual(checkTaskCard(card, correct), { conflict: false, missing: 0, blocked: 0 })
    const conflict = report({ constraints: [
      { text, certain: true }, { text: prefix + '用户：允许移动底稿。', certain: true },
    ], files: [] })
    assert.equal(assessReport(state, conflict).level, 'red')
    assert.equal(checkTaskCard(card, conflict).conflict, true)
  }
})

test('a neighbouring independent ban survives an exception on another action', () => {
  const text = 'Do not move the sketch'
  const constraints = [{ text: 'Do not edit the proof; unless archived. Do not move the sketch.', certain: true }]
  const recalled = report({ constraints, files: [] })
  const state = { ...baseState(), pins: [{ text }] }
  assert.equal(assessReport(state, recalled).counts.pinsMatched, 1)
  const card = { items: [{ kind: 'ban', text }], requirements: [] }
  assert.deepEqual(checkTaskCard(card, recalled), { conflict: false, missing: 0, blocked: 0 })
})

test('manual verdict wins and survives', () => {
  let state = compact(baseState())
  state = applyGuardEvent(state, event('command/run', { commandId: 'cmd-2', name: 'guard', args: 'red 约束丢了三项', source: { kind: 'user' } }, 30))
  state = applyGuardEvent(state, event('command/done', { commandId: 'cmd-2', kind: 'success', text: '已记录' }, 31))
  assert.equal(state.userVerdict.level, 'red')
  assert.equal(state.probe.status, 'answered')
  assert.equal(effectiveVerdict(state).level, 'red')
})

test('new compaction invalidates the old verdict', () => {
  let state = compact(baseState())
  state = applyGuardEvent(state, event('command/run', { commandId: 'cmd-3', name: 'guard', args: 'green', source: { kind: 'user' } }, 30))
  state = applyGuardEvent(state, event('command/done', { commandId: 'cmd-3', kind: 'success', text: 'ok' }, 31))
  assert.equal(effectiveVerdict(state).level, 'green')
  assert.equal(buildView(state).effective.seq, 31)
  state = applyGuardEvent(state, event('compaction/summary', { compactionId: 'c2', shadowedTokenCount: 5000 }, 40))
  state = applyGuardEvent(state, event('compaction/end', { compactionId: 'c2', turn: 1 }, 41))
  assert.equal(state.probe.status, 'due')
  assert.equal(state.userVerdict, null)
  assert.equal(effectiveVerdict(state), null)
})

test('parseReport accepts marker and fenced forms', () => {
  const marker = parseReport('text\nDSH_GUARD_JSON: ' + JSON.stringify(report()), 1, 2, 3)
  assert.ok(marker !== null)
  assert.equal(marker.verdict, 'green')
  const fenced = parseReport('```json\n' + JSON.stringify(report({ verdict: 'yellow' })) + '\n```', 1, 2, 3)
  assert.ok(fenced !== null)
  assert.equal(fenced.verdict, 'yellow')
  assert.equal(parseReport('no json here', 1, 2, 3), null)
})

test('write footprint extracts write/edit/str_replace_editor', () => {
  assert.deepEqual(
    { path: 'src/a.js', added: 2, removed: 0 },
    (() => {
      const result = writeFromToolCall('write', JSON.stringify({ path: 'src/a.js', content: 'a\nb' }), cwd)
      return { path: result.path, added: result.added, removed: result.removed }
    })(),
  )
  const edit = writeFromToolCall('edit', JSON.stringify({ path: 'src/a.js', old_string: 'a', new_string: 'b\nc' }), cwd)
  assert.equal(edit.added, 2)
  assert.equal(edit.removed, 1)
  const str = writeFromToolCall('str_replace_editor', JSON.stringify({ command: 'str_replace', path: 'src/a.js', old_str: 'x', new_str: 'y' }), cwd)
  assert.equal(str.added, 1)
})

test('handoff markdown contains constraints, files, next step and opener', () => {
  let state = compact(baseState())
  state.pins = [{ text: '不要改动 dsh-context 包', at: 1, seq: 1 }]
  state.report = {
    verdict: 'red',
    constraints: [{ text: '不要改动 dsh-context 包', source: 'user', certain: true }],
    files: [{ path: 'src/a.js', change: '加校验', reason: '防空值', certain: true }],
    nextStep: '运行单测',
    verify: ['npm test'],
    unknowns: [],
    spotCheckFile: 'src/a.js',
    at: 2,
    seq: 2,
    forCompactionSeq: state.lastCompaction.seq,
    assessment: { level: 'red', reasons: ['测试'], checks: {}, counts: {}, comparedAt: 2 },
  }
  const markdown = buildHandoffMarkdown({ state, sessionId: 'session-1' })
  assert.match(markdown, /上下文交接单/)
  assert.match(markdown, /不要改动 dsh-context 包/)
  assert.match(markdown, /src\/a\.js/)
  assert.match(markdown, /npm test/)
  assert.match(markdown, /新对话开场白/)
})

test('probe prompt carries the marker and the JSON contract but no answers', () => {
  const prompt = buildProbePrompt('auto')
  assert.ok(prompt.includes(PROBE_MARKER))
  assert.ok(prompt.includes('DSH_GUARD_JSON'))
  assert.ok(prompt.includes('绿色') === false)
  assert.ok(prompt.includes('本会话刚刚完成一次上下文压缩'))
})

test('guard command grammar', () => {
  assert.deepEqual(parseGuardCommand(''), { verb: 'status', text: '' })
  assert.deepEqual(parseGuardCommand('check'), { verb: 'check', text: '' })
  assert.deepEqual(parseGuardCommand('red 约束丢了'), { verb: 'verdict', level: 'red', reason: '约束丢了' })
  assert.deepEqual(parseGuardCommand('pin 不要改配置'), { verb: 'pin', text: '不要改配置' })
  assert.deepEqual(parseGuardCommand('bogus'), { verb: 'unknown', text: 'bogus' })
})

test('view is stable for unchanged state', () => {
  const state = compact(baseState())
  const first = buildView(state)
  const second = buildView(state)
  assert.notEqual(first, second) // buildView returns a fresh object; the plugin caches it by state
  assert.equal(first.headline, second.headline)
  assert.equal(first.v, 19)
  assert.throws(() => stateSchema.parse({ ...state, v: 18 }), /unsupported/)
  assert.throws(() => stateSchema.parse({ ...state, v: 17 }), /unsupported/)
  assert.throws(() => stateSchema.parse({ ...state, v: 7 }), /unsupported/)
})

test('replaying a notice cannot revive a green assessment from an earlier card policy', () => {
  const recalled = report({
    constraints: [{ text: 'Do not edit the proof; unless archived', source: 'user', certain: true }],
    files: [],
  })
  const previous = { conflict: false, missing: 0, blocked: 0 }
  const replay = (guardCardCheck, version) => applyGuardEvent(baseState(), event('user/message', {
    role: 'user',
    content: [{ type: 'text', text: '自检完成' }],
    source: { kind: PROBE_SOURCE, [REPORT_FIELD]: JSON.stringify(recalled), guardCardCheck,
      ...(version === undefined ? {} : { guardCardVersion: version }) },
  }, 7))
  for (const version of [undefined, STATE_VERSION - 1]) {
    const state = replay(previous, version)
    assert.equal(effectiveVerdict(state).level, 'yellow')
    assert.equal(state.report.assessment.checks.constraints, 'warn')
    assert.match(state.report.assessment.reasons.join(' '), /重新核对/)
    assert.equal(effectiveVerdict(replay({ ...previous, conflict: true }, version)).level, 'red')
  }
  assert.equal(effectiveVerdict(replay(previous, STATE_VERSION)).level, 'green')
  assert.equal(effectiveVerdict(replay(null, undefined)).level, 'green')
})

test('old projection caches must replay under the qualified pin check', () => {
  const state = baseState()
  const old = { ...state, v: 13, report: { ...report(), assessment: { level: 'green' } } }
  assert.equal(stateSchema.parse(state), state)
  assert.throws(() => stateSchema.parse(old), /unsupported contextGuard state version: 13/)
})

test('explicit polarity reversal cannot pass by sharing words', () => {
  assert.equal(matchesPin('禁止发布到生产环境', ['允许发布到生产环境']), false)
  assert.equal(matchesPin('禁止发布到生产环境', ['不得发布到生产环境']), true)
  assert.equal(matchesPin('禁止发布到生产环境', ['禁止发布到生产环境', '允许发布到生产环境']), false)
  assert.equal(matchesPin('Do not deploy to production', ['Deploy to production']), false)
})

test('status text is readable', () => {
  const state = compact(baseState())
  const text = buildStatusText(state)
  assert.match(text, /上下文交接哨兵/)
  assert.match(text, /自检状态/)
  assert.match(text, /\/guard check/)
})

// The real-world report that used to grade yellow in a healthy 29% context
// conversation: 12 files written, 5 helper files omitted, 3 shell-written paths
// flagged as "phantom", 2 honest unknowns, model self-reported green.
test('bookkeeping noise does not demote a green self-report', () => {
  const state = compact(baseState())
  state.files = Array.from({ length: 12 }, (_, i) => ({
    path: `src/f${i}.js`,
    abs: native(`src/f${i}.js`),
    writes: 1,
    added: 1,
    removed: 0,
    lastAt: i,
  }))
  const report = {
    verdict: 'green',
    constraints: [{ text: '不要改动 dsh-context 包', source: 'user', certain: true }],
    files: [
      { path: 'src/f0.js', change: '改', reason: '修复空值', certain: true },
      { path: 'src/f1.js', change: '改', reason: '修复空值', certain: true },
      { path: 'src/f2.js', change: '改', reason: '修复空值', certain: true },
      { path: 'src/f3.js', change: '改', reason: '修复空值', certain: true },
      { path: 'src/f4.js', change: '改', reason: '修复空值', certain: true },
      { path: 'src/f5.js', change: '改', reason: '修复空值', certain: true },
      { path: 'src/f6.js', change: '改', reason: '修复空值', certain: true },
      { path: 'C:\\\\Users\\\\me\\\\.dsh\\\\sessions\\\\a\\\\session.v4.jsonl.zstd', change: '修复', reason: '会话修复', certain: true },
      { path: 'backup.zstd', change: '备份', reason: '回滚保险', certain: true },
      { path: '.dsh-repair/patch.mjs', change: '脚本', reason: '修复工具', certain: true },
    ],
    nextStep: '继续',
    verify: ['node --test test/core.test.mjs'],
    unknowns: ['原对话在列表里的位置', 'handoff 尚未验证'],
    spotCheckFile: '',
    at: 10,
  }
  const result = assessReport(state, report)
  assert.equal(result.level, 'green')
  assert.equal(result.counts.missing, 5)
  assert.equal(result.counts.phantom, 3)
  assert.ok(result.reasons.some((reason) => reason.includes('不降级')))
})

test('major omissions and evidence-free reports still demote', () => {
  const state = compact(baseState())
  state.files = Array.from({ length: 6 }, (_, i) => ({
    path: `src/f${i}.js`,
    abs: native(`src/f${i}.js`),
    writes: 1,
    added: 1,
    removed: 0,
    lastAt: i,
  }))
  const result = assessReport(state, {
    verdict: 'green',
    constraints: [{ text: '不要改动 dsh-context 包', source: 'user', certain: true }],
    files: [{ path: 'src/f0.js', change: '改', reason: '修复空值', certain: true }],
    nextStep: '继续',
    verify: ['npm test'],
    unknowns: [],
    at: 10,
  })
  assert.equal(result.level, 'yellow')
  assert.match(result.reasons.join('\n'), /漏报/)
})

test('sparse coverage requires verification without inferring memory loss', () => {
  const state = compact(baseState())
  state.files = Array.from({ length: 64 }, (_, i) => ({
    path: `outputs/Kimi_DeepSeek_20261101/F${i}.md`,
    abs: native(`outputs/Kimi_DeepSeek_20261101/F${i}.md`),
    writes: 1,
    added: 1,
    removed: 0,
    lastAt: i,
  }))
  const result = assessReport(state, {
    verdict: 'green',
    constraints: [{ text: '不要改动 dsh-context 包', source: 'user', certain: true }],
    files: [
      { path: 'outputs/Kimi_DeepSeek_20261101/F0.md', change: '交付', reason: '交接文档', certain: true },
      { path: 'outputs/Kimi_DeepSeek_20261101/F1.md', change: '交付', reason: '状态板', certain: true },
      { path: 'outputs/Kimi_DeepSeek_20261101/F2.md', change: '交付', reason: '验收记录', certain: true },
      { path: 'outputs/Kimi_DeepSeek_20261101/F3.md', change: '交付', reason: '验收记录', certain: true },
      { path: 'outputs/Kimi_DeepSeek_20261101/F4.md', change: '交付', reason: '验收记录', certain: true },
    ],
    nextStep: '继续下一个任务',
    verify: ['python -m unittest'],
    unknowns: ['a', 'b', 'c', 'd', 'e'],
    at: 10,
  })
  assert.equal(result.level, 'yellow')
  assert.equal(result.checks.files, 'warn')
  assert.equal(result.counts.missing, 59)
  assert.doesNotMatch(result.reasons.join('\n'), /记忆.*失效|交接/)
  assert.match(result.reasons.join('\n'), /模型自评 green/)
})

test('advice never expands permissions or prescribes switching on one alert', () => {
  assert.doesNotMatch(adviceFor('green'), /扩范围/)
  assert.doesNotMatch(buildAdviceMessage('red'), /立即交接|新开对话/)
  assert.match(adviceFor('red'), /核对/)
})

test('a report with no file names is a local coverage warning', () => {
  const state = compact(baseState())
  state.files = Array.from({ length: 12 }, (_, i) => ({
    path: `src/f${i}.js`,
    abs: native(`src/f${i}.js`),
    writes: 1,
    added: 1,
    removed: 0,
    lastAt: i,
  }))
  const result = assessReport(state, {
    verdict: 'green',
    constraints: [{ text: '不要改配置', source: 'user', certain: true }],
    files: [],
    nextStep: '继续',
    verify: ['npm test'],
    unknowns: [],
    at: 10,
  })
  assert.equal(result.level, 'yellow')
  assert.match(result.reasons.join('\n'), /待核验/)
})

test('/guard show bumps the dock epoch so a hidden dock can return', () => {
  let state = baseState()
  assert.equal(state.dockEpoch, 0)
  state = applyGuardEvent(state, event('command/run', { commandId: 'cmd-1', name: 'guard', args: 'show', source: { kind: 'user' } }, 30))
  state = applyGuardEvent(state, event('command/done', { commandId: 'cmd-1', kind: 'success', text: 'ok' }, 31))
  assert.equal(state.dockEpoch, 1)
  assert.equal(buildView(state).dockEpoch, 1)
})

test('report carries the optional handoff fields', () => {
  const report = parseReport(
    'DSH_GUARD_JSON: ' + JSON.stringify({
      verdict: 'green',
      objective: 'ship the parser',
      constraints: [],
      files: [],
      done: ['parser built and fuzzed'],
      verified: [{ command: 'npm test', result: '12 passed' }],
      decisions: [{ decision: 'use a queue', reason: 'API rate limits', rejected: false }],
      failedAttempts: ['polling hit 429'],
      nextStep: 'wire it into the CLI',
      verify: ['npm test'],
      unknowns: [],
    }),
    10,
    11,
    null,
  )
  assert.equal(report.objective, 'ship the parser')
  assert.deepEqual(report.done, ['parser built and fuzzed'])
  assert.equal(report.verified[0].result, '12 passed')
  assert.equal(report.decisions[0].decision, 'use a queue')
  assert.equal(report.failedAttempts[0], 'polling hit 429')
})

test('handoff instruction demands the full session content', () => {
  const state = compact(baseState())
  state.pins.push({ text: 'do not touch the public API', at: 1, seq: 1 })
  const prompt = buildHandoffInstruction(state, { draftPath: '.dsh-handoff/HANDOFF-x.md' })
  const outline = prompt.split('\n').filter(line => /^[12]\. \*\*/u.test(line))
  assert.match(outline[0], /未固定.*直接禁令.*写入依据/)
  assert.doesNotMatch(outline[0], /用户的大目标/)
  assert.match(outline[1], /目标.*资料范围.*非目标.*授权/)
  assert.match(prompt, /用户原话.*时间.*条件.*执行权限/)
  assert.match(prompt, /不得.*已获授权.*已执行/)
  for (const section of [
    '任务来源与授权边界',
    '目标与完成标准',
    '进度盘点',
    '关键决策与理由',
    '涉及文件清单',
    '已知坑与失败尝试',
    '当前卡点与未完成项',
    '下一步',
    '约束',
    '复跑命令与结果',
  ]) {
    assert.ok(prompt.includes(section), `missing ${section}`)
  }
  assert.match(prompt, /凭回忆写/)
  assert.match(prompt, /不允许用“未提供\/待补充”占位/)
  assert.match(prompt, /do not touch the public API/)
  assert.match(prompt, /\.dsh-handoff\/HANDOFF-x\.md/)
  assert.ok(!prompt.includes('要我写交接单'), 'the popup asks; the instruction does not')
})

test('handoff instruction keeps history and evidence proportional to the actual request', () => {
  const prompt = buildHandoffInstruction(baseState())
  assert.match(prompt, /短任务.*十节.*无.*不得.*补写/u)
  assert.match(prompt, /撤回.*旧说法.*倒推.*旧任务/u)
  assert.match(prompt, /纯对话.*原话.*回复.*不.*查文件/u)
  assert.match(prompt, /写作规则.*只适用于.*交接单.*不得.*接手人.*验收条件/u)
  assert.match(prompt, /材料.*原意.*后文.*不重复/u)
  assert.doesNotMatch(prompt, /明确标注“无法确认”/u)
  assert.doesNotMatch(prompt, /状态必须对应真实文件|结论必须能被文件或命令复核/u)
})

test('handoff progress distinguishes separate work from conditions on a single reply', () => {
  const prompt = buildHandoffInstruction(baseState())
  const progress = prompt.split('\n').find(line => line.startsWith('3. **进度盘点**'))
  assert.match(progress, /用户.*转述.*工作/u)
  assert.match(progress, /内容.*格式.*禁令.*不算进度/u)
  assert.match(progress, /纯对话.*一项.*一句话.*状态.*依据.*不列.*表/u)
  assert.match(progress, /其他情况.*表格.*大项.*当前状态.*可核验依据/u)
  assert.match(progress, /一份.*独立进展.*各占一行.*来源/u)
})

test('handoff instruction separates a supplied follow-up from a missing original check', () => {
  const prompt = buildHandoffInstruction(baseState())
  assert.match(prompt, /补交.*后续消息.*已补.*不.*待办/u)
  assert.match(prompt, /未核对原件.*不能.*用户.*补交/u)
})

test('handoff instruction distinguishes unseen commands from proof that nothing ran', () => {
  const prompt = buildHandoffInstruction(baseState())
  assert.match(prompt, /10\. .*复跑命令与结果.*实际执行.*可核实.*未见记录.*不要断言没有执行/u)
})

test('handoff instruction labels only the pins supplied for this draft', () => {
  const state = baseState()
  state.report = parseReport('DSH_GUARD_JSON: ' + JSON.stringify(report()), 15000, 15, null)
  const ordinary = buildHandoffInstruction(state)
  assert.match(ordinary, /自检报告里的约束[^\n]*\n- 不要改动 dsh-context 包/u)
  assert.match(ordinary, /本次指示未列出固定禁令.*第 9 节.*普通约束.*不标为固定/u)
  assert.doesNotMatch(ordinary, /固定禁令逐条写在第 9 节/u)

  state.pins.push({ text: '不要对外发布', at: 1, seq: 1 })
  const pinned = buildHandoffInstruction(state)
  assert.doesNotMatch(pinned, /本次指示未列出固定禁令/u)
  assert.match(pinned, /当前固定禁令[^\n]*\n- 不要对外发布\n\n/u)
  assert.match(pinned, /仅把.*当前固定禁令.*第 9 节.*普通约束.*不标为固定/u)
  for (const prompt of [ordinary, pinned]) assert.match(prompt, /不从旧对话继承授权/u)
})

test('handoff instruction keeps only the supported next steps and prior evidence', () => {
  const prompt = buildHandoffInstruction(baseState())
  assert.doesNotMatch(prompt, /3[–-]5 条|第一步应该跑什么/u)
  assert.match(prompt, /只有一步就只写一步.*未指定.*不添加.*确认.*读取.*命令/u)
  assert.match(prompt, /本次写入.*尚无回执.*旧.*回执/u)
  assert.match(prompt, /无法核实.*不得.*本人.*没有/u)
  assert.match(prompt, /只列现行要求.*旧.*第 4 节/u)
  assert.match(prompt, /相对路径.*本机绝对路径/u)
})

test('handoff draft never prescribes a file check or pads a chat-only action', () => {
  for (const nextSteps of [[], ['只在聊天里回答两行'], ['核对排序', '给出两行结果']]) {
    const draft = buildHandoffMarkdown({
      state: baseState(), sessionId: 'single-owner', extra: { currentCard: true, nextSteps },
    })
    const section = draft.split('## 6. 下一步')[1].split('## 7.')[0]
    const opening = draft.split('## 新对话开场白')[1]
    assert.doesNotMatch(draft, /3[–-]5 条|以磁盘和 git 为准|复述完再开始动手/u)
    assert.match(opening, /只按.*下一步.*不授予执行权限/u)
    assert.doesNotMatch(draft, /补上可执行的验证命令|交接前请用|没有固定约束，也没有自检报告/u)
    for (const part of [section, opening.split('\n下一步：\n')[1]]) {
      assert.deepEqual(part.split('\n').filter(line => /^\d+\. /u.test(line)),
        nextSteps.map((step, i) => `${i + 1}. ${step}`))
    }
  }
})

test('a suggested command is neither an executed check nor a handoff prerequisite', () => {
  const state = baseState()
  state.report = parseReport('DSH_GUARD_JSON: ' + JSON.stringify({
    ...report(), verify: ['node hypothetical-check.mjs'], verified: [], nextStep: '只在聊天里回复两行',
  }), 15000, 15, null)
  const prompt = buildHandoffInstruction(state)
  const draft = buildHandoffMarkdown({ state, sessionId: 'commands' })
  for (const text of [prompt, draft]) {
    assert.match(text, /自检建议.*不.*已执行.*\n[\s\S]*node hypothetical-check\.mjs/u)
    assert.doesNotMatch(text, /本会话用过的验证命令|验收标准（可执行）|交接后必须先跑|交接前至少跑/u)
  }
  assert.equal(draft.split('node hypothetical-check.mjs').length, 2)
  assert.doesNotMatch(draft.split('## 6. 下一步')[1], /node hypothetical-check/u)
})

test('handoff instruction distinguishes the host request from evidence of user authority', () => {
  const prompt = buildHandoffInstruction(baseState(), { draftPath: '.dsh-handoff/HANDOFF-x.md' })
  assert.match(prompt, /这是宿主发出的交接单写作指示/)
  assert.doesNotMatch(prompt, /用户已确认要写交接单/)
  assert.match(prompt, /能核实的触发动作或用户原话.*无法核实/)
  assert.match(prompt, /只写本交接单.*其他操作/)
  assert.match(prompt, /旧版与现行要求.*第 4 节/)
  assert.match(prompt, /固定禁令.*第 9 节/)
  assert.match(prompt, /未指定.*标为未指定/)
})

test('handoff instruction never treats a risk verdict as confirmation of handoff', () => {
  const state = baseState()
  state.report = parseReport('DSH_GUARD_JSON: ' + JSON.stringify(report()), 15000, 15, null)
  state.report.assessment = assessReport(state, state.report)
  assert.ok(effectiveVerdict(state))
  for (const userVerdict of [null, { level: 'red', at: 21000, seq: 21, reason: 'review' }]) {
    const subject = { ...state, userVerdict }
    const prompt = buildHandoffInstruction(subject)
    assert.ok(prompt.includes(effectiveVerdict(subject).level.toUpperCase()))
    assert.doesNotMatch(prompt, /人工确认后的交接|用户已确认要写交接单/)
  }
})

test('handoff markdown uses the seven-section framework', () => {
  const state = compact(baseState())
  state.report = parseReport(
    'DSH_GUARD_JSON: ' + JSON.stringify({
      verdict: 'yellow',
      objective: 'ship the parser',
      constraints: [{ text: 'do not touch the public API', source: 'user', certain: true }],
      files: [{ path: 'src/parser.js', change: 'added AST walker', reason: 'parser rewrite', certain: true }],
      done: ['parser built and fuzzed'],
      verified: [{ command: 'npm test', result: '12 passed' }],
      decisions: [
        { decision: 'use a queue', reason: 'API rate limits', rejected: false },
        { decision: 'rewrite with regexes', reason: 'unmaintainable', rejected: true },
      ],
      failedAttempts: ['polling hit 429'],
      nextStep: 'wire it into the CLI',
      verify: ['npm test'],
      unknowns: ['flag default'],
    }),
    10,
    11,
    null,
  )
  state.report.assessment = assessReport(state, state.report)
  const markdown = buildHandoffMarkdown({ state, sessionId: 'session-1' })
  for (const heading of [
    '## 1. 目标与完成标准',
    '## 2. 当前状态',
    '## 3. 关键决策与理由',
    '## 4. 涉及文件清单',
    '## 5. 已知坑与失败尝试',
    '## 6. 下一步',
    '## 7. 约束',
    '## 新对话开场白',
  ]) {
    assert.ok(markdown.includes(heading), `missing ${heading}`)
  }
  assert.match(markdown, /ship the parser/)
  assert.match(markdown, /use a queue/)
  assert.match(markdown, /rewrite with regexes/)
  assert.match(markdown, /polling hit 429/)
  assert.match(markdown, /12 passed/)
  assert.match(markdown, /do not touch the public API/)
})

test('activation output flattens to text', () => {
  assert.equal(textFromOutput('plain'), 'plain')
  assert.equal(textFromOutput([{ type: 'text', text: 'a' }, { type: 'image' }, { type: 'text', text: 'b' }]), 'a\nb')
  assert.equal(textFromOutput(undefined), '')
  assert.equal(textFromOutput([]), '')
})

test('background verdict notice carries no A/B/C dump and no machine JSON', () => {
  const state = baseState()
  const report = parseReport(
    'DSH_GUARD_JSON: ' + JSON.stringify({
      verdict: 'yellow',
      constraints: [{ text: '不要改配置', source: 'user', certain: true }],
      files: [],
      nextStep: '继续',
      verify: ['npm test'],
      unknowns: [],
      spotCheckFile: '',
    }),
    1000,
    5,
    null,
  )
  const assessment = assessReport(state, report)
  const notice = buildVerdictNotice(report, assessment)
  assert.equal(notice.level, assessment.level)
  assert.match(notice.text, /后台自检完成/)
  assert.ok(!notice.text.includes('DSH_GUARD_JSON'))
  assert.ok(!notice.text.includes('A.'))
  assert.ok(notice.summary.length > 0 && notice.summary.length <= 120)
})

test('background verdict folds from source[REPORT_FIELD] without an answer turn', () => {
  const report = {
    verdict: 'green',
    constraints: [{ text: '不要改配置', source: 'user', certain: true }],
    files: [],
    nextStep: '继续',
    verify: ['npm test'],
    unknowns: [],
    spotCheckFile: '',
  }
  const state = applyGuardEvent(
    baseState(),
    event('user/message', {
      role: 'user',
      content: [{ type: 'text', text: '交接哨兵 · 后台自检完成：🟢 GREEN' }],
      source: { kind: PROBE_SOURCE, [REPORT_FIELD]: JSON.stringify(report) },
    }, 7),
  )
  assert.equal(state.probe.status, 'answered')
  assert.ok(state.report !== null)
  assert.equal(state.report.verdict, 'green')
  assert.ok(state.report.assessment !== null)
  assert.equal(state.report.assessment.level, 'green')
  assert.equal(effectiveVerdict(state).level, 'green')
})

