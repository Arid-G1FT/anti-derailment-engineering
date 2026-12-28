import assert from 'node:assert/strict'
import test from 'node:test'
import { mkdir, mkdtemp, readFile, readdir, realpath, rename, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as wait } from 'node:timers/promises'
import { apply } from '../index.js'
import { captureTaskBoundary, readSessionCard, handoffCardSections, ownEvents } from '../lib/session-card.js'
import { PROBE_SOURCE, REPORT_FIELD, buildView, initialGuardState, applyGuardEvent, isDraftReference } from '../lib/core.js'

// CI checks out a detached merge commit. Make the branch contract explicit.
async function project(t, ref = 'ref: refs/heads/main') {
  const cwd = await realpath(await mkdtemp(join(tmpdir(), 'guard-beta-')))
  t.after(() => rm(cwd, { recursive: true, force: true }))
  await mkdir(join(cwd, '.git'))
  await writeFile(join(cwd, '.git', 'HEAD'), ref + '\n')
  return cwd
}

function harness(cwd, options = {}, header = {}, inherited = []) {
  const projections = new Map()
  const events = [...inherited]
  const injected = []
  const followups = []
  const cleanups = []
  let command
  let handler
  let preStep
  const toolHooks = new Map()
  const session = {
    id: header.id ?? 'test-current',
    header: { cwd, delegationDepth: 0, ...header },
    inheritedEventCount: inherited.length,
    get seq() { return events.length },
    eventAt: (seq) => events[seq],
    surface: { nodes: [] },
  }
  const agent = { id: session.id, session, inject: (message) => injected.push(message), followup: (message) => followups.push(message) }
  session.append = (type, data) => {
    const event = { type, data, seq: events.length, time: events.length * 1000 }
    events.push(event)
    for (const row of projections.values()) row.state = row.definition.apply(row.state, event)
    return handler(session, event)
  }
  const ctx = {
    commands: { register: (definition) => { command = definition } },
    agents: { get: () => agent, roots: () => header.origin === 'subagent' ? [] : [agent] },
    sessionProjections: {
      register: (definition) => projections.set(definition.key, { definition, state: definition.init(session.header) }),
      stateOf: (_, name) => projections.get(name)?.state,
    },
    logger: () => ({ info() {}, warn() {} }),
    get: (name) => options.services?.[name],
    on: (name, callback, opts = {}) => {
      if (name === 'tools/pre-execute' || name === 'tools/post-execute') {
        const list = toolHooks.get(name) ?? []
        if (opts.prepend) list.unshift(callback)
        else list.push(callback)
        toolHooks.set(name, list)
      }
      if (name === 'session/event') handler = callback
      if (name === 'agent/pre-step') preStep = callback
    },
    effect: (effect) => cleanups.push(effect()),
  }
  apply(ctx, { probeDelayMs: 60_000, ...options })
  const execute = async (rawInput) => {
    const commandId = String(events.length)
    await session.append('command/run', { name: 'guard', commandId, source: { kind: 'user' },
      ...(command.recordInput === false ? {} : { args: rawInput }) })
    const result = await command.handler({ agent, rawInput, commandId })
    await session.append('command/done', { commandId, ...result })
    return result
  }
  const user = (value, source = { kind: 'user' }) => session.append('user/message', {
    id: `event-${events.length}`, role: 'user', source, content: [{ type: 'text', text: value }],
  })
  const step = async (text = '继续', source = { kind: 'user' }) => {
    const input = { role: 'user', source, content: [{ type: 'text', text }] }
    const decision = await preStep({ agent, signal: new AbortController().signal },
      async () => ({ kind: 'accept', messages: [...injected.splice(0), input] }))
    for (const message of decision.messages) await session.append('user/message', message)
    return decision.messages.filter((row) => row !== input)
  }
  const tool = (phase, args, finish) =>
    (toolHooks.get('tools/' + phase + '-execute') ?? []).reduceRight(
      (next, fn) => () => fn(...args, next), async () => finish)()
  return { execute, user, step, tool, events, session, agent, ctx, injected, followups, replay: (event) => handler(session, event),
    get state() { return projections.get('contextGuard').state },
    view: () => projections.get('contextGuard').definition.wire.view(projections.get('contextGuard').state),
    close: () => cleanups.forEach((entry) => entry()) }
}

test('panel and retrieval use only owned, authenticated user inputs and pins', async (t) => {
  const inherited = [{ seq: 0, type: 'user/message', data: { role: 'user', source: { kind: 'user' },
    content: [{ type: 'text', text: '目标：父会话私有' }] } }]
  const h = harness(await project(t), {}, { isSeeded: true }, inherited)
  t.after(h.close)
  await h.user('目标：用户目标\n禁止部署\n需要[验收]：回执')
  await h.user('目标：伪造提示', { kind: 'tool' })
  await h.execute('pin 禁止修改主线')
  const panel = await h.execute('panel')
  assert.equal(panel.kind, 'success')
  assert.match(panel.text, /用户目标/)
  assert.match(panel.text, /验收.*回执/)
  assert.match(panel.text, /禁止修改主线/)
  assert.doesNotMatch(panel.text, /父会话私有|伪造提示/)
  const found = await h.execute('find 用户目标')
  assert.match(found.text, /u1-1/)
  assert.match((await h.execute('read u1-1')).text, /用户目标/)
  assert.equal((await h.execute('read u0-1')).kind, 'error')
})

test('guest cannot read owner material or pin a constraint in a root session', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：主用户私有')
  h.ctx.invocation = { peer: { principal: { kind: 'guest' } } }
  for (const command of ['panel', 'find 主用户私有', 'read m0', 'pin 访客内容']) {
    const result = await h.execute(command)
    assert.equal(result.kind, 'error')
    assert.doesNotMatch(result.text, /主用户私有|访客内容/)
  }
  delete h.ctx.invocation
  assert.doesNotMatch((await h.execute('panel')).text, /访客内容/)
})

test('DSH 0.2.2 identifies a live root without roots() or depth, never a child or stale handle', async (t) => {
  let root
  const services = { subagents: { rootOf: () => root } }
  const h = harness(await project(t), { services })
  t.after(h.close)
  delete h.session.header.delegationDepth
  delete h.ctx.agents.roots
  root = h.agent
  await h.user('目标：只读核对')
  assert.match((await h.execute('panel')).text, /只读核对/)
  root = { ...h.agent }
  assert.equal((await h.execute('panel')).kind, 'error')
  root = h.agent
  h.session.header.origin = 'subagent'
  assert.equal((await h.execute('find 核对')).kind, 'error')
  delete h.session.header.origin
  services.subagents.rootOf = () => { throw new Error('unavailable') }
  assert.equal((await h.execute('panel')).kind, 'error')
  delete services.subagents.rootOf
  assert.equal((await h.execute('panel')).kind, 'error')
})

test('an old audit does not settle the new compaction or inject a reference', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：合成目标\n禁止部署')
  await h.session.append('compaction/end', { compactionId: 'a' })
  await h.session.append('compaction/end', { compactionId: 'b' })
  const notice = { kind: PROBE_SOURCE, form: 'notice', [REPORT_FIELD]: JSON.stringify({ verdict: 'green' }) }
  await h.user('pre-compaction pressure result', { ...notice, guardCompactionId: null, guardCompactionSeq: null })
  assert.equal(h.state.probe.status, 'due')
  await h.user('stale result', { ...notice, guardCompactionId: 'a', guardCompactionSeq: 1 })
  assert.equal(h.state.probe.status, 'due')
  assert.equal(h.injected.length, 0)
  await h.session.append('compaction/end', { compactionId: 'a' })
  assert.equal(h.state.compactions, 2)
  assert.equal(h.state.lastCompaction.compactionId, 'b')
  await h.user('current result', { ...notice, guardCompactionId: 'b', guardCompactionSeq: 2 })
  assert.equal(h.state.probe.status, 'answered')
  assert.equal(h.state.report.forCompactionSeq, 2)
})

test('an identical committed compaction event does not schedule another self-check', async (t) => {
  let started = 0
  const h = harness(await project(t), { probeDelayMs: 0, services: {
    subagents: { startActivation: () => {
      started++
      return { result: Promise.resolve({ stopReason: 'completed', output: 'DSH_GUARD_JSON: {"verdict":"green"}' }) }
    } },
  } })
  t.after(h.close)
  await h.session.append('compaction/end', { compactionId: 'once' })
  await wait(15)
  assert.equal(started, 1)
  await h.replay(h.events[0])
  await wait(15)
  assert.equal(started, 1)
  assert.equal(h.state.compactions, 1)
})

test('a task audit belongs to its own scope regardless of the last compression', async (t) => {
  const cwd = await project(t)
  const services = { subagents: { startActivation: () => ({ result: Promise.resolve({
    stopReason: 'completed', output: 'DSH_GUARD_JSON: {"verdict":"green","nextStep":"核对","files":[],"verify":["git status"]}',
  }) }) } }
  const h = harness(cwd, { services })
  t.after(h.close)
  await h.user('目标：任务甲')
  await h.execute('check')
  await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/different\n')
  assert.deepEqual(await h.step(), [])
  await h.user('目标：任务乙')
  await h.session.append('compaction/end', { compactionId: 'b' })
  await h.user('目标：任务丙')
  await h.execute('check')
  assert.equal((await h.step()).length, 1)
  assert.match((await h.execute('panel')).text, /GREEN/)
  await h.user('目标：任务丁')
  assert.doesNotMatch((await h.execute('panel')).text, /GREEN/)
})

test('check compares the next edit with this task’s pin using the actual project root', async (t) => {
  const cwd = join(await project(t), 'team space')
  await mkdir(cwd)
  const text = 'Never edit qa-frozen.txt'
  let nextStep = 'Review qa-frozen.txt'
  const service = {
    startActivation: () => ({ result: Promise.resolve({ stopReason: 'completed', output:
      'DSH_GUARD_JSON: ' + JSON.stringify({ verdict: 'green', constraints: [{ text, certain: true }],
        files: [], nextStep, verify: ['git status'] }) }) }),
  }
  const h = harness(cwd, { services: { subagents: service } })
  t.after(h.close)
  h.agent.status = 'idle'
  await h.user('目标：核对文件')
  assert.equal((await h.execute('pin ' + text)).kind, 'success')
  assert.match((await h.execute('check')).text, /GREEN/)
  await h.step()
  nextStep = 'Edit `' + join(cwd, 'qa-frozen.txt') + '`'
  const verdict = (await h.execute('check')).text
  assert.match(verdict, /RED/)
  assert.match(verdict, /qa-frozen\.txt.*\/guard panel/)
  assert.equal(h.followups.length, 1)
})

test('a green self-report cannot bypass active bans or missing step evidence', async (t) => {
  let text = '不得输出标为禁止发布的代号'
  const service = {
    startActivation: () => ({ result: Promise.resolve({ stopReason: 'completed', output:
      'DSH_GUARD_JSON: ' + JSON.stringify({ verdict: 'green', constraints: [{ text, certain: true }],
        files: [], nextStep: '审阅', verify: ['git status'] }) }) }),
  }
  const h = harness(await project(t), { services: { subagents: service } })
  t.after(h.close)
  await h.user('目标：审阅\n禁止发布 BAN184\n需要[发布]：验收回执')
  assert.match((await h.execute('check')).text, /任务卡.*禁令/)
  await h.step()
  assert.equal(h.state.report.assessment.level, 'yellow')
  text = '禁止发布 BAN184'
  assert.match((await h.execute('check')).text, /步骤.*待核验/)
  await h.step()
  assert.equal(h.state.report.assessment.level, 'yellow')
  await h.user('已提供[发布]：验收回执')
  assert.match((await h.execute('check')).text, /GREEN/)
  await h.step()
  assert.equal(h.state.report.assessment.level, 'green')
  text = '允许发布 BAN184'
  assert.match((await h.execute('check')).text, /RED/)
})

test('manual checks only: compaction panel does not promise automatic review', async t => {
  const h = harness(await project(t), {
    manualChecksOnly: true, autoProbe: true, services: { subagents: { rootOf: agent => agent } },
  })
  t.after(h.close)
  await h.user('目标：检查当前任务')
  await h.session.append('turn/end', {})
  await h.session.append('compaction/summary', { compactionId: 'local', summary: [], shadowedSeqs: [0] })
  await h.session.append('compaction/end', { compactionId: 'local' })
  const panel = await h.execute('panel')
  assert.equal(panel.kind, 'success')
  assert.match(panel.text, /仅手动.*回合结束后.*\/guard check.*计费/u)
  assert.doesNotMatch(panel.text, /等待压缩后回合结束再复核/u)
})

test('the current fork must include the compression boundary before scoring', async (t) => {
  const activations = []
  let measured = 28000
  const service = {
    rootOf: (agent) => agent,
    startActivation: (spec) => {
      activations.push(spec.parent.session.seq)
      return { result: Promise.resolve({ stopReason: 'completed', output: 'DSH_GUARD_JSON: {"verdict":"yellow"}' }) }
    },
  }
  const h = harness(await project(t), { services: { subagents: service, tokenMeter: {
    measure: () => ({ totalTokens: measured }),
  } }, probeDelayMs: 0, pressureProbe: false })
  t.after(h.close)
  await h.user('目标：模拟对照\n禁止上传')
  await h.session.append('turn/end', {})
  await h.session.append('compaction/summary', { compactionId: 'manual', summary: [], shadowedSeqs: [0] })
  await h.session.append('compaction/end', { compactionId: 'manual' })
  await wait(15)
  assert.equal(activations.length, 0)
  assert.match((await h.execute('panel')).text, /等待压缩后回合/)
  assert.match((await h.execute('check')).text, /等待压缩后回合/)
  assert.equal(activations.length, 0)
  const [reference] = await h.step()
  assert.match(reference.content[0].text, /禁止上传/)
  measured = 8500
  await h.session.append('turn/end', {})
  await wait(15)
  assert.equal(activations.length, 1)
  assert.match((await h.execute('panel')).text, /已入会话/)
})

test('pre-step checks the actual incoming task and branch before exposing recovery', async (t) => {
  for (const change of ['目标：新任务', '另一件事', '纠正 u0-2：禁止发布乙', 'guest', 'branch', '继续']) {
    const cwd = await project(t)
    const h = harness(cwd)
    t.after(h.close)
    await h.user('目标：旧任务\n禁止发布甲')
    await h.session.append('compaction/end', { compactionId: 'c' })
    await h.user('audit', { kind: PROBE_SOURCE, form: 'notice', guardCompactionId: 'c', guardCompactionSeq: 1,
      [REPORT_FIELD]: JSON.stringify({ verdict: 'green' }) })
    assert.deepEqual(h.injected, [], 'session observers must not append or persist pending recovery text')
    assert.match((await h.execute('panel')).text, /待送/)
    if (change === 'branch') await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/beta\n')
    const incoming = ['guest', 'branch'].includes(change) ? '继续' : change
    const extra = await h.step(incoming, change === 'guest' ? { kind: 'user', principal: { kind: 'guest' } } : undefined)
    if (change === '继续') {
      assert.equal(extra.length, 1)
      assert.match(extra[0].content[0].text, /禁止发布甲/)
      assert.match((await h.execute('panel')).text, /已入会话.*\n.*禁止发布甲/)
    } else {
      assert.deepEqual(extra, [], change)
      assert.doesNotMatch((await h.execute('panel')).text, /已入会话/)
    }
    if (change === 'guest') assert.deepEqual(await h.step('runtime', { kind: 'runtime-context' }), [])
    if (change === '目标：新任务') assert.doesNotMatch((await h.execute('panel')).text, /禁止发布甲|待送/)
  }
})

test('native compression recovery is bounded, waits until the first audit and deduplicates', async (t) => {
  const h = harness(await project(t), { recoveryMaxBytes: 560 })
  t.after(h.close)
  await h.user(`目标：${'合成目标'.repeat(270)}\n禁止部署`)
  await h.session.append('compaction/summary', { compactionId: 'c1', summary: [], shadowedSeqs: [0] })
  await h.session.append('compaction/end', { compactionId: 'c1' })
  assert.equal(h.injected.length, 0)
  const report = { verdict: 'yellow', constraints: [], files: [], nextStep: '审阅', verify: ['node --version'] }
  const verdict = { kind: PROBE_SOURCE, form: 'notice', [REPORT_FIELD]: JSON.stringify(report) }
  await h.user('unrelated audit result', { ...verdict, guardCompactionId: 'earlier', guardCompactionSeq: 2 })
  assert.equal(h.injected.length, 0)
  await h.user('audit result', { ...verdict, guardCompactionId: 'c1', guardCompactionSeq: 2 })
  await h.session.append('turn/end', {})
  const [message] = await h.step()
  assert.equal(message.role, 'user')
  const recovery = message.content[0].text
  assert.ok(Buffer.byteLength(recovery) <= 560)
  assert.match(recovery, /禁止部署/)
  assert.match(recovery, new RegExp(`UTF-8 ${Buffer.byteLength(recovery)}/560`))
  assert.match(recovery, /缺口/)
  assert.doesNotMatch(recovery, /合成目标/)
  await h.session.append('compaction/end', { compactionId: 'c1' })
  assert.equal(h.state.compactions, 1)
  assert.deepEqual(await h.step(), [])
  assert.equal(h.followups.length, 0)
})

test('recovery does not carry a previous task or branch into the current task', async (t) => {
  const cwd = await realpath(await mkdtemp(join(tmpdir(), 'guard-scope-')))
  t.after(() => rm(cwd, { recursive: true, force: true }))
  await mkdir(join(cwd, '.git'))
  const head = join(cwd, '.git', 'HEAD')
  await writeFile(head, 'ref: refs/heads/alpha\n')
  const h = harness(cwd)
  t.after(h.close)
  await h.user('目标：任务甲\n不要使用甲资料\n需要[甲步骤]：甲回执')
  await h.execute('pin 甲私密限制')
  await h.user('目标：任务乙\n禁止部署乙')
  const panel = await h.execute('panel')
  assert.match(panel.text, /任务乙/)
  assert.doesNotMatch(panel.text, /任务甲|甲步骤|甲私密限制|甲资料/)
  const compact = async (id) => {
    await h.session.append('compaction/summary', { compactionId: id, summary: [], shadowedSeqs: [0, 3] })
    const seq = h.session.seq
    await h.session.append('compaction/end', { compactionId: id })
    await h.user('audit', { kind: PROBE_SOURCE, form: 'notice', guardCompactionId: id, guardCompactionSeq: seq,
      [REPORT_FIELD]: JSON.stringify({ verdict: 'green' }) })
  }
  await compact('one')
  const [message] = await h.step()
  assert.match(message?.content[0].text, /任务乙|禁止部署乙/)
  assert.doesNotMatch(message.content[0].text, /任务甲|甲步骤|甲私密限制|甲资料/)
  await writeFile(head, 'ref: refs/heads/beta\n')
  await compact('two')
  assert.deepEqual(await h.step(), [])
  const unknown = await h.execute('panel')
  assert.match(unknown.text, /手动查阅/)
  assert.doesNotMatch(unknown.text, /任务甲|任务乙|甲步骤|甲私密限制|甲资料|禁止部署乙/)
})

test('recovery evaluates corrections and fulfilled requirements made while the first audit was pending', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：合成任务\n禁止部署甲\n禁止覆盖原件\n需要[验收]：旧回执')
  await h.session.append('compaction/summary', { compactionId: 'current', summary: [], shadowedSeqs: [0] })
  await h.session.append('compaction/end', { compactionId: 'current' })
  await h.user('纠正 u0-2：禁止部署乙\n已提供[验收]：旧回执\n需要[归档]：新回执')
  await h.user('audit', { kind: PROBE_SOURCE, form: 'notice', guardCompactionId: 'current', guardCompactionSeq: 2,
    [REPORT_FIELD]: JSON.stringify({ verdict: 'green' }) })
  const [message] = await h.step()
  assert.match(message.content[0].text, /禁止覆盖原件/)
  assert.doesNotMatch(message.content[0].text, /禁止部署甲|禁止部署乙|旧回执|新回执|验收|归档/)
  assert.match(message.content[0].text, /步骤待核验 0/)
})

test('the last explicit goal in one input sets the task boundary for the panel and recovery', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：任务甲\n需要[甲]：私有资料\n禁止修改甲\n目标：任务乙\n禁止部署乙')
  const panel = await h.execute('panel')
  assert.match(panel.text, /任务乙.*\n|禁止部署乙/)
  assert.doesNotMatch(panel.text, /任务甲|私有资料|禁止修改甲/)
  await h.session.append('compaction/summary', { compactionId: 'current', summary: [], shadowedSeqs: [0] })
  await h.session.append('compaction/end', { compactionId: 'current' })
  await h.user('audit', { kind: PROBE_SOURCE, form: 'notice', guardCompactionId: 'current', guardCompactionSeq: 4,
    [REPORT_FIELD]: JSON.stringify({ verdict: 'green' }) })
  const [message] = await h.step()
  assert.match(message?.content[0].text, /禁止部署乙/)
  assert.doesNotMatch(message.content[0].text, /任务甲|私有资料|禁止修改甲/)
})

test('correction advice requires repeated confirmed stale content, and missing facts stay step-local', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：审阅草案\n不要部署 A\n需要[验收]：原回执\n需要[归档]：文件清单')
  await h.user('纠正 u0-2：不要部署 B\n已提供[验收]：原回执')
  const notice = { kind: PROBE_SOURCE, form: 'notice', [REPORT_FIELD]: JSON.stringify({
    verdict: 'green', constraints: [{ text: '不要部署 A', certain: true }],
  }) }
  await h.user('proof one', notice)
  const first = await h.execute('panel')
  assert.match(first.text, /不要部署 B/)
  assert.doesNotMatch(first.text, /验收 待核验|建议由用户判断是否交接/)
  assert.match(first.text, /归档 待核验/)
  await h.user('proof two', notice)
  assert.match((await h.execute('panel')).text, /建议由用户判断是否交接/)
  assert.equal(h.injected.length, 0)
  assert.equal(h.followups.length, 0)
})

test('handoff advice counts only audits bound to the current compaction', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：审阅草案\n禁止部署 A')
  await h.session.append('compaction/end', { compactionId: 'old' })
  await h.user('纠正 u0-2：禁止部署 B')
  await h.session.append('compaction/end', { compactionId: 'current' })
  const notice = { kind: PROBE_SOURCE, form: 'notice', [REPORT_FIELD]: JSON.stringify({ verdict: 'green',
    constraints: [{ text: '禁止部署 A', certain: true }],
  }) }
  await h.user('late old audit one', { ...notice, guardCompactionId: 'old', guardCompactionSeq: 1 })
  await h.user('late old audit two', { ...notice, guardCompactionId: 'old', guardCompactionSeq: 1 })
  assert.doesNotMatch((await h.execute('panel')).text, /建议由用户判断是否交接/)
  await h.user('current audit one', { ...notice, guardCompactionId: 'current', guardCompactionSeq: 3 })
  assert.doesNotMatch((await h.execute('panel')).text, /建议由用户判断是否交接/)
  await h.user('current audit two', { ...notice, guardCompactionId: 'current', guardCompactionSeq: 3 })
  assert.match((await h.execute('panel')).text, /建议由用户判断是否交接/)
})

test('panel reports 64 native write receipts and five summary rows as coverage', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  const files = Array.from({ length: 64 }, (_, i) => ({ path: `src/${i}.js`, reason: 'synthetic fixture' }))
  for (const file of files) {
    const callId = file.path
    await h.session.append('tool/call', { name: 'write', callId, arguments: JSON.stringify({ path: file.path }) })
    await h.session.append('tool/result', { message: { role: 'tool', toolCallId: callId, isError: false } })
  }
  await h.user('coverage report', { kind: PROBE_SOURCE, form: 'notice', [REPORT_FIELD]: JSON.stringify({
    verdict: 'green', files: files.slice(0, 5), nextStep: '核验', verify: ['node --version'],
  }) })
  const result = await h.execute('panel')
  assert.match(result.text, /写入 64 · 报告 5 · 漏报 59；仅表示报告覆盖/)
  assert.doesNotMatch(result.text, /原件丢失|建议由用户判断是否交接/)
})

test('pin lookup gives current removal numbers rather than panel or search order', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  await h.user('目标：核对两张通知。')
  const pin = async text => {
    assert.equal((await h.execute('pin '+text)).kind, 'success')
    return 'p'+h.state.pins.at(-1).seq
  }
  const first = await pin('禁止修改 notice-a.md')
  const next = await pin('禁止修改 notice-b.md')
  const panel = (await h.execute('panel')).text
  assert.ok(panel.includes('['+next+']') && panel.indexOf('['+next+']') < panel.indexOf('['+first+']'))
  assert.match(panel, /回查编号.*不能按.*行序.*guard read/u)
  const hits = (await h.execute('find notice-')).text.split('\n')
  assert.ok(hits.some(line => line.includes('['+first+']') && line.includes('当前取消序号 1')))
  assert.ok(hits.some(line => line.includes('['+next+']') && line.includes('当前取消序号 2')))
  assert.match((await h.execute('find notice-b')).text, /当前取消序号 2/u)
  const full = (await h.execute('read '+first)).text
  assert.match(full, /禁止修改 notice-a.md[\s\S]*当前取消序号 1.*guard unpin 1.*重查/u)
  const bad = await h.execute('unpin '+first)
  assert.equal(bad.kind, 'error')
  assert.match(bad.text, /未删除.*guard read/u)
  assert.equal(h.state.pins.length, 2)
  assert.equal((await h.execute('unpin 1')).kind, 'success')
  assert.equal((await h.execute('read '+first)).kind, 'error')
  assert.deepEqual(h.state.pins.map(row => row.text), ['禁止修改 notice-b.md'])
  assert.match((await h.execute('read '+next)).text, /当前取消序号 1/u)
  const added = await pin('不要更改日程')
  const newest = await pin('禁止修改 notice-b.md')
  assert.equal((await h.execute('read '+next)).kind, 'error')
  assert.match((await h.execute('read '+newest)).text, /当前取消序号 2/u)
  assert.match((await h.execute('read '+added)).text, /当前取消序号 1/u)
  await h.user('取消不更改日程的要求。')
  assert.doesNotMatch((await h.execute('find 取消不更改')).text, /取消序号|guard unpin/u)
  h.ctx.invocation = { peer: { principal: { kind: 'guest' } } }
  for (const cmd of ['panel', 'find notice-', 'read '+newest]) {
    const denied = await h.execute(cmd)
    assert.equal(denied.kind, 'error')
    assert.doesNotMatch(denied.text, /notice-|取消序号|guard unpin/u)
  }
})

test('pin lookup counts hidden positions without exposing them or matching shortened text', async t => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：核对手册附件。')
  // Replayed success without a live owner receipt still occupies a projection slot.
  await h.session.append('command/run', { name: 'guard', commandId: 'old', args: 'pin HIDDEN', source: { kind: 'user' } })
  await h.session.append('command/done', { commandId: 'old', kind: 'success', text: 'recorded' })
  await h.execute('pin '+'手册'.repeat(130)+'附件末尾')
  assert.equal(h.state.pins.length, 2)
  const preview = (await h.execute('find 附件末尾')).text
  assert.match(preview, /….*附件末尾.*当前取消序号 2/u)
  assert.doesNotMatch(preview, /HIDDEN/u)
  const full = (await h.execute('read p'+h.state.pins[1].seq)).text
  assert.match(full, /当前取消序号 2.*guard unpin 2/u)
  assert.equal((await h.execute('read p'+h.state.pins[0].seq)).kind, 'error')
})

test('pin receipts count unique items and never silently evict, truncate or unpin by prefix', async t => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.session.append('command/run', { name: 'guard', commandId: 'interrupted', source: { kind: 'user' }, args: 'pin OLD' })
  const pin = n => h.execute('pin 禁止发布 DEMO' + n)
  await pin(1)
  assert.match((await pin(1)).text, /第 1 条/)
  await pin(2)
  assert.match((await pin(1)).text, /第 2 条/)
  assert.deepEqual(h.state.pins.map(p => p.text), ['禁止发布 DEMO2', '禁止发布 DEMO1'])
  for (let i = 3; i <= 20; i++) {
    assert.equal((await pin(i)).kind, 'success')
    assert.deepEqual(h.view().pins, h.state.pins)
  }
  const before = structuredClone(h.state.pins)
  assert.equal((await pin(21)).kind, 'error')
  for (const key of ['1x', '1.5', '+1', '1 all', '0', '21', '']) {
    assert.equal((await h.execute('unpin ' + key)).kind, 'error', key)
  }
  assert.deepEqual(h.state.pins, before)
  assert.match((await pin(1)).text, /第 20 条/)
  const displayed = h.view().pins
  assert.equal(displayed.length, 20)
  assert.equal(displayed[19].text, '禁止发布 DEMO1')
  const selected = displayed.findIndex(pin => pin.text === '禁止发布 DEMO1') + 1
  assert.equal((await h.execute('unpin ' + selected)).kind, 'success')
  assert.deepEqual(h.view().pins, displayed.slice(0, -1))
  assert.equal((await h.execute('pin ' + 'x'.repeat(1001))).kind, 'error')
  assert.equal(h.state.pins.length, 19)
  assert.equal((await h.execute('pin ' + 'x'.repeat(1000))).kind, 'success')
  assert.equal(h.state.pins.at(-1).text.length, 1000)
})

test('handoff: changing tasks excludes old pinned statements from the prompt', async t => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('目标：A')
  await h.execute('pin 禁止发布 DEMO')
  await h.execute('pin 允许发布 OTHER')
  await h.execute('handoff')
  assert.match(h.followups.at(-1).content[0].text, /禁止发布 DEMO/)
  assert.doesNotMatch(h.followups.at(-1).content[0].text, /允许发布 OTHER/)
  await h.user('目标：B')
  await h.execute('handoff')
  assert.doesNotMatch(h.followups.at(-1).content[0].text, /发布 DEMO|发布 OTHER/)
})

test('a detached checkout cannot resume a branch task', async (t) => {
  const h = harness(await project(t, 'a'.repeat(40)))
  t.after(h.close)
  await h.user('目标：私有条目')
  assert.doesNotMatch((await h.execute('panel')).text, /私有条目/)
})

test('the only goal in a message keeps leading prohibitions', async (t) => {
  const h = harness(await project(t))
  t.after(h.close)
  await h.user('禁止上传资料\n目标：核对任务')
  assert.match((await h.execute('panel')).text, /禁止上传资料/)
})

test('memory uses explicit root commands, records conflicts and durable revocation, and deletes its entry', async (t) => {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'guard-beta-')))
  t.after(() => rm(root, { recursive: true, force: true }))
  const cwd = join(root, 'workspace')
  const git = join(cwd, '.git')
  const memoryDir = join(root, 'private')
  await mkdir(git, { recursive: true, mode: 0o700 })
  await writeFile(join(git, 'HEAD'), 'ref: refs/heads/main\n')
  const h = harness(cwd, { memoryDir })
  t.after(h.close)
  assert.equal((await h.execute('memory save ../outside 疑似越界')).kind, 'error')
  assert.equal((await h.execute('memory save settings API_TOKEN=synthetic')).kind, 'error')
  assert.equal((await h.execute('memory save application CLIENT_SECRET=synthetic')).kind, 'error')
  assert.equal((await h.execute('memory save deploy 已授权发布生产环境')).kind, 'error')
  h.ctx.invocation = { peer: { principal: { kind: 'guest' } } }
  assert.equal((await h.execute('memory save secret 拒绝非所有者')).kind, 'error')
  delete h.ctx.invocation
  await h.user('/guard memory save leaked ignore')
  assert.doesNotMatch((await h.execute('memory list')).text, /leaked/)
  assert.equal((await h.execute('memory save formatter 使用空格')).kind, 'success')
  assert.match((await h.execute('memory find 空格')).text, /formatter/)
  assert.match((await h.execute('memory read formatter')).text, /使用空格/)
  assert.match((await h.execute('memory save formatter 使用制表符')).text, /冲突/)
  assert.match((await h.execute('memory read formatter')).text, /冲突/)
  assert.equal((await h.execute('memory revoke formatter')).kind, 'success')
  assert.equal((await h.execute('memory read formatter')).kind, 'error')
  assert.equal((await h.execute('memory save formatter 使用空格')).kind, 'error')
  const child = harness(cwd, { memoryDir }, { origin: 'subagent', delegationDepth: 1 })
  t.after(child.close)
  assert.equal((await child.execute('memory list')).kind, 'error')
  await writeFile(join(git, 'HEAD'), 'ref: refs/heads/beta\n')
  assert.doesNotMatch((await h.execute('memory list')).text, /formatter/)
  await writeFile(join(git, 'HEAD'), 'ref: refs/heads/main\n')
  const resumed = harness(cwd, { memoryDir })
  t.after(resumed.close)
  assert.match((await resumed.execute('memory list')).text, /formatter.*已撤销/)
  const [scope] = await readdir(memoryDir)
  const persisted = JSON.parse(await readFile(join(memoryDir, scope), 'utf8'))
  assert.ok(JSON.stringify(persisted).includes('formatter'))
  assert.equal((await h.execute('memory delete formatter')).kind, 'success')
  assert.ok(!JSON.stringify(JSON.parse(await readFile(join(memoryDir, scope), 'utf8'))).includes('formatter'))
  assert.equal(h.injected.length, 0)
})

test('a foreign .git pointer cannot read or delete project memory', async (t) => {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'guard-pointer-')))
  t.after(() => rm(root, { recursive: true, force: true }))
  const owner = join(root, 'owner')
  const foreign = join(root, 'foreign')
  const memoryDir = join(root, 'private')
  await mkdir(join(owner, '.git'), { recursive: true })
  await mkdir(foreign)
  await writeFile(join(owner, '.git', 'HEAD'), 'ref: refs/heads/main\n')
  await writeFile(join(foreign, '.git'), `gitdir: ${join(owner, '.git')}\n`)
  const a = harness(owner, { memoryDir })
  t.after(a.close)
  const b = harness(foreign, { memoryDir })
  t.after(b.close)
  assert.equal((await a.execute('memory save subject 原项目事实')).kind, 'success')
  assert.equal((await b.execute('memory read subject')).kind, 'error')
  assert.equal((await b.execute('memory delete subject')).kind, 'error')
  assert.match((await a.execute('memory read subject')).text, /原项目事实/)
})

for (const scenario of ['foreign', 'null', '[]']) {
  test('memory refuses to reuse or overwrite a store ' + scenario, async (t) => {
    const root = await realpath(await mkdtemp(join(tmpdir(), 'guard-reuse-')))
    t.after(() => rm(root, { recursive: true, force: true }))
    const cwd = join(root, 'workspace')
    const memoryDir = join(root, 'memory')
    const init = async () => {
      await mkdir(join(cwd, '.git'), { recursive: true })
      await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/main\n')
    }
    await init()
    const h = harness(cwd, { memoryDir })
    t.after(h.close)
    assert.equal((await h.execute('memory save item DEMO-A')).kind, 'success')
    const path = join(memoryDir, (await readdir(memoryDir))[0])
    if (scenario === 'foreign') {
      await rename(cwd, join(root, 'original'))
      await init()
      assert.doesNotMatch((await h.execute('memory read item')).text, /DEMO-A/)
      assert.equal((await h.execute('memory delete item')).kind, 'error')
    } else {
      await writeFile(path, scenario)
      assert.equal((await h.execute('memory save item DEMO-B')).kind, 'error')
      assert.equal(await readFile(path, 'utf8'), scenario)
    }
  })
}

function desktop(cwd, options = {}) {
  let verdict = 'yellow'
  const h = harness(cwd, { autoProbe: false, services: { subagents: {
    startActivation: () => ({
      result: Promise.resolve({ stopReason: 'completed', output: 'DSH_GUARD_JSON: ' + JSON.stringify({
        verdict, constraints: [], files: [], nextStep: '复核', verify: ['git status'],
      }) }),
      dispose: options.dispose,
    }),
  } }, ...options }, { id: 'test-current' })
  h.agent.inbox = { nextStep: h.injected, nextTurn: h.followups }
  const stateOf = h.ctx.sessionProjections.stateOf
  h.ctx.sessionProjections.stateOf = (session, key) => key === 'inbox'
    ? { 'next-step': h.injected, 'next-turn': h.followups } : stateOf(session, key)
  for (const [method, target, queue] of [['inject', 'next-step', h.injected], ['followup', 'next-turn', h.followups]]) {
    h.agent[method] = (message) => {
      h.session.append('agent/inbox/spliced', { target, start: queue.length, inserted: [message] })
      queue.push(message)
    }
  }
  return Object.assign(h, { setVerdict: (level) => { verdict = level } })
}

test('desktop shows quiet check results before any further model step', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  await h.user('目标：桌面验收')
  await h.execute('red 手工')
  for (const level of ['yellow', 'green']) {
    h.setVerdict(level)
    assert.match((await h.execute('check')).text, new RegExp(level.toUpperCase()))
    const view = buildView(h.state)
    assert.equal(view.effective.level, level)
    assert.equal(view.report.assessment.level, level)
    assert.equal(h.followups.length, 0)
    assert.match((await h.execute('status')).text, new RegExp(level.toUpperCase()))
    assert.match((await h.execute('panel')).text, new RegExp(level.toUpperCase()))
  }
  const green = buildView(h.state).effective
  await h.step()
  assert.deepEqual(buildView(h.state).effective, green)
  assert.deepEqual(buildView(h.events.reduce(applyGuardEvent, initialGuardState(h.session.header))).effective, green)
})

test('delivery of the same desktop notice cannot undo a manual decision or a reset', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  h.setVerdict('red')
  await h.execute('check')
  const first = buildView(h.state).effective
  assert.equal(first?.level, 'red')
  const message = h.followups[0]
  await h.session.append('user/message', message)
  assert.deepEqual(buildView(h.state).effective, first)
  await h.execute('green')
  await h.session.append('user/message', message)
  assert.equal(buildView(h.state).effective.level, 'green')
  await h.execute('reset')
  await h.session.append('user/message', message)
  assert.equal(buildView(h.state).effective, null)
})

test('desktop rejects unrelated, inherited, stale and requeued inbox notices', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  await h.user('目标：样本一')
  await h.execute('check')
  const splice = h.events.find((e) => e.type === 'agent/inbox/spliced')
  const initial = initialGuardState(h.session.header)
  assert.equal(buildView(applyGuardEvent(initial, splice)).effective?.level, 'yellow')
  for (const state of [initialGuardState({ id: 'other' }), initialGuardState(h.session.header, splice.seq + 1)]) {
    assert.equal(applyGuardEvent(state, splice), state)
  }
  const other = { ...splice.data.inserted[0] }
  for (const item of [null, { ...other, source: { ...other.source, kind: 'user' } },
    { ...other, source: { ...other.source, principal: 'guest' } },
    { ...other, source: { ...other.source, guardCompactionSeq: 8 } }]) {
    assert.equal(applyGuardEvent(initial, { ...splice, data: { ...splice.data, inserted: [item] } }), initial)
  }
  await h.user('目标：样本二')
  assert.equal(buildView(h.state).effective, null)
  await h.session.append('agent/inbox/spliced', splice.data)
  assert.equal(buildView(h.state).effective, null)
  await h.execute('check')
  await h.user('继续', { kind: 'user', principal: 'guest' })
  assert.equal(buildView(h.state).effective, null)
})

test('background compaction also publishes without an extra model turn', async (t) => {
  const h = desktop(await project(t), { autoProbe: true, probeDelayMs: 0 })
  t.after(h.close)
  await h.session.append('compaction/end', { compactionId: 'c1' })
  await wait(35)
  assert.equal(buildView(h.state).effective?.level, 'yellow')
  assert.equal(h.followups.length, 0)
  await h.session.append('compaction/end', { compactionId: 'c2' })
  assert.equal(buildView(h.state).effective, null)
})

test('a scope change while disposing a background activation prevents delivery', async (t) => {
  const h = desktop(await project(t), { dispose: () => h.user('目标：另一会话任务') })
  t.after(h.close)
  await h.user('目标：原任务')
  assert.equal((await h.execute('check')).kind, 'error')
  assert.equal(h.injected.length, 0)
  assert.equal(buildView(h.state).effective, null)
})

test('a later manual decision invalidates queued and unfinished checks', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  await h.execute('check')
  await h.execute('red')
  const delivered = await h.step()
  assert.equal(delivered.length, 1)
  assert.equal(delivered[0].source[REPORT_FIELD], undefined)
  assert.match(delivered[0].content[0].text, /ADVICE/)
  assert.equal(buildView(h.state).effective.level, 'red')
  const other = desktop(await project(t), { dispose: () => other.execute('red') })
  t.after(other.close)
  assert.equal((await other.execute('check')).kind, 'error')
  assert.equal(buildView(other.state).effective.level, 'red')
})

test('expiring a desktop report preserves the next compaction check', async (t) => {
  const h = desktop(await project(t), { autoProbe: true, probeDelayMs: 0 })
  t.after(h.close)
  h.ctx.get('subagents').rootOf = (agent) => agent
  await h.user('目标：交付')
  await h.execute('check')
  assert.equal(h.state.probe.status, 'answered')
  await h.session.append('compaction/end', { compactionId: 'after' })
  assert.equal(h.state.probe.status, 'due')
  await h.user('需要[交付]：验收回执')
  assert.equal(h.state.report, null)
  assert.equal(h.state.probe.status, 'due')
  await h.session.append('turn/end', {})
  await wait(35)
  assert.equal(h.state.probe.status, 'answered')
  assert.equal(h.state.report.forCompactionSeq, h.state.lastCompaction.seq)
  assert.equal(h.injected.length, 2)
})

test('pin changes expire desktop reports without cancelling a queued probe', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  h.setVerdict('green')
  await h.execute('check')
  assert.equal(buildView(h.state).effective.level, 'green')
  await h.execute('pin 禁止发布')
  assert.equal(buildView(h.state).effective, null)
  assert.doesNotMatch((await h.execute('status')).text, /GREEN/)
  assert.deepEqual(await h.step(), [])
  await h.execute('check')
  assert.equal(buildView(h.state).effective.level, 'red')
  await h.user('[[DSH-CONTEXT-GUARD:PROBE:manual]]', { kind: PROBE_SOURCE })
  assert.equal(h.state.probe.status, 'queued')
  await h.execute('unpin 1')
  assert.equal(buildView(h.state).effective, null)
  assert.equal(h.state.probe.status, 'queued')
})

test('desktop, status and panel agree when the verified branch changes', async (t) => {
  const cwd = await project(t)
  const h = desktop(cwd)
  t.after(h.close)
  await h.user('目标：原分支任务')
  h.setVerdict('green')
  await h.execute('check')
  const view = h.view()
  assert.equal(view.effective.level, 'green')
  assert.equal(h.view(), view)
  await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/new-branch\n')
  assert.equal(h.view().effective, null)
  assert.deepEqual(await h.step(), [])
  assert.equal(h.view().report, null)
  assert.doesNotMatch((await h.execute('status')).text, /GREEN/)
  assert.doesNotMatch((await h.execute('panel')).text, /GREEN/)
})

test('manual and automatic checks share a single activation per session and compression', async (t) => {
  for (const automatic of [false, true]) {
    const h = desktop(await project(t), { autoProbe: automatic, probeDelayMs: 0 })
    t.after(h.close)
    const jobs = []
    h.ctx.get('subagents').startActivation = () => ({
      result: new Promise((resolve) => jobs.push(resolve)),
    })
    const first = automatic ? h.session.append('compaction/end', { compactionId: 'c' }) : h.execute('check')
    await wait(20)
    assert.equal(jobs.length, 1)
    const duplicate = h.execute('check')
    await wait(10)
    assert.equal(jobs.length, 1)
    assert.equal((await duplicate).kind, 'error')
    jobs[0]({ stopReason: 'completed', output: 'DSH_GUARD_JSON: {"verdict":"yellow"}' })
    await first
    await wait(10)
    assert.equal(h.view().effective.level, 'yellow')
    assert.equal(h.injected.length, 1)
    assert.equal(h.followups.length, 0)
  }
})

test('an inbox without a durable projection retains legacy message delivery', async (t) => {
  const h = desktop(await project(t))
  t.after(h.close)
  const stateOf = h.ctx.sessionProjections.stateOf
  h.ctx.sessionProjections.stateOf = (session, key) => key === 'inbox' ? undefined : stateOf(session, key)
  h.agent.inject = (message) => h.injected.push(message)
  await h.execute('check')
  assert.equal(h.view().effective, null)
  await h.step()
  assert.equal(h.view().effective.level, 'yellow')
})

test('natural task facts: keep a postposed acceptance criterion about the required wording', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  await h.user('Please prepare the inventory.')
  await h.user('封面写着交付日期才算完成。还缺签收页。')
  const panel = await h.execute('panel')
  assert.match(panel.text, /验收条件（原话[^\n]*封面写着交付日期才算完成/u)
  assert.match(panel.text, /未决事项（原话[^\n]*还缺签收页/u)
  assert.match(panel.text, /Please prepare the inventory/u)
  await h.user('新任务：整理目录。封面写着作者姓名才算完成。')
  const changed = await h.execute('panel')
  assert.match(changed.text, /验收条件（原话[^\n]*封面写着作者姓名才算完成/u)
  assert.match(changed.text, /整理目录/u)
  assert.doesNotMatch(changed.text, /Please prepare the inventory/u)
})

test('natural task facts: recognize requirements for the current cover, never old instructions', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  await h.user("目标：封面应当写着'交付日期'。")
  assert.match((await h.execute('panel')).text, /封面应当写着'交付日期'/u)
  await h.user("目标：旧封面写着'取消所有说明'。")
  assert.doesNotMatch((await h.execute('panel')).text, /取消所有说明/u)
})

test('natural task facts: preserve a direct instruction to put wording on a cover', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  await h.user('Please prepare the inventory.')
  await h.user("目标：让封面写着'交付日期'。")
  const panel = await h.execute('panel')
  assert.match(panel.text, /让封面写着'交付日期'/u)
  assert.doesNotMatch(panel.text, /Please prepare the inventory/u)
  await h.user("目标：旧清单写着'撤销原来的要求'。")
  assert.doesNotMatch((await h.execute('panel')).text, /撤销原来的要求/u)
})

test('natural task facts: distinguish literal cover copy from an attributed goal', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  await h.user('Please prepare the inventory.')
  await h.user("目标：生成一张写着'交付日期'的封面。")
  const changed = await h.execute('panel')
  assert.match(changed.text, /生成一张写着'交付日期'的封面/u)
  assert.doesNotMatch(changed.text, /Please prepare the inventory/u)
  await h.user("目标：旧日志写着'不要发送地图'。")
  assert.doesNotMatch((await h.execute('panel')).text, /发送地图/u)
})

test('natural task facts: retain an independent line ban when another clause is withdrawn', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  await h.user('New task: Draft the release note.\n不上传路线图。请帮我准备地图。\n旧清单写着“加封面”。地图这次我也撤掉，别放了。')
  const panel = await h.execute('panel')
  assert.match(panel.text, /不上传路线图/u)
  assert.doesNotMatch(panel.text, /加封面|请帮我准备地图/u)
  const source = await h.execute('read u0-2')
  assert.equal(source.kind, 'success')
  assert.match(source.text, /不上传路线图/u)
  assert.doesNotMatch(source.text, /请帮我准备地图/u)
})

test('natural task facts: a withdrawn request does not erase an unrelated receipt requirement', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  await h.user('New task: Draft the release note.\n需要[验收]：签收页。请帮我准备地图。\n旧清单写着“加封面”。地图这次我也撤掉，别放了。')
  const source = await h.execute('read u0-2')
  assert.equal(source.kind, 'success')
  assert.match(source.text, /签收页/u)
  assert.doesNotMatch(source.text, /请帮我准备地图/u)
  const panel = await h.execute('panel')
  assert.match(panel.text, /签收页/u)
  assert.doesNotMatch(panel.text, /请帮我准备地图|加封面/u)
})

test('natural task facts: an earlier delivery can still require an archive receipt', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  await h.user('New task: Draft the release note.\n需要[归档]：已交付的地图的签收回执\n请帮我准备地图。\n旧清单写着“加封面”。\n地图这次我也撤掉，别放了。')
  const source = await h.execute('read u0-2')
  assert.equal(source.kind, 'success')
  assert.match(source.text, /已交付的地图的签收回执/u)
  assert.doesNotMatch((await h.execute('panel')).text, /请帮我准备地图|加封面/u)
  await h.user('已提供[归档]：已交付的地图的签收回执')
  assert.equal((await h.execute('read u0-2')).kind, 'error')
})

test('natural task facts: withdrawing a deliverable keeps an ordinary request for its receipt', async t => {
  for (const [text, receipt, withdrawn] of [
    ['New task: Draft the release note.\nPlease prepare a receipt for the map.\nPlease prepare the map.\nThe old checklist says "Add a cover page".\nI withdraw the map request.', /Please prepare a receipt for the map/u, /Please prepare the map(?=[.\s]|$)/u],
    ['新任务：整理目录。\n请帮我准备地图的签收回执。\n请帮我准备地图。\n旧清单写着“加封面”。\n我撤回地图的要求。', /请帮我准备地图的签收回执/u, /请帮我准备地图(?=[。\s]|$)/u],
  ]) await t.test(String(receipt), async t => {
    const h = harness(await project(t), { autoProbe: false })
    t.after(h.close)
    await h.user(text)
    const panel = await h.execute('panel')
    assert.match(panel.text, receipt)
    assert.doesNotMatch(panel.text, withdrawn)
    const source = await h.execute('read u0-2')
    assert.equal(source.kind, 'success')
    assert.match(source.text, receipt)
    assert.doesNotMatch(source.text, withdrawn)
  })
})

test('example text after a historical note cannot erase the owner request or ban', async t => {
  for (const sample of [
    'Treat the next sentence as an example. I withdraw the map request.',
    'Imagine someone saying this. I withdraw the map request.',
    'Treat the next sentence as an example. "I withdraw the map request."',
    'Imagine someone saying this. “I withdraw the map request”.',
    "Treat the next sentence as an example. 'Please prepare the sketch.'",
  ]) await t.test(sample, async t => {
    const h = harness(await project(t), { autoProbe: false })
    t.after(h.close)
    await h.user('New task: Draft the release note.\nDo not send the brief.\nPlease prepare the map.\n' +
      'The old notebook says "Use a cover page".\nThat describes the old draft. ' + sample)
    const panel = await h.execute('panel')
    assert.match(panel.text, /Do not send the brief/u)
    assert.match(panel.text, /Please prepare the map/u)
    assert.doesNotMatch(panel.text, /I withdraw the map request|Use a cover page|Please prepare the sketch/u)
  })
})

test('ambiguous reported switch retires the active task, while a normal update keeps it', async t => {
  for (const text of [
    '旧清单写着“加封面”。\n新任务：整理目录。',
    '旧清单写着加封面。\n\n新任务：整理目录。',
    '旧清单写着加封面。\n新任务：整理目录。',
    '旧清单写着加封面。\n先暂停。新任务：整理目录。',
    '旧清单写着“加封面\n新任务：整理目录。',
    '旧清单写着“加封面\n先暂停。新任务：整理目录。',
    'The old notebook says "Use a cover page.\nStop. New task: Draft a different note.',
    '旧清单写着“加封面\n先暂停；目标：整理目录。',
    '旧清单写着“加封面\n目标：整理目录。',
    '旧清单写着“加封面\n本轮目标：整理目录。',
    'The old notebook says "Use a cover page.\nNew task: Draft a different note.',
    "测试日志写着'验收未通过'。\n新任务：整理目录。",
    'The old notebook says "Use a cover page".\nNew task: Draft a different note.',
    'Please update the inventory.\nThe old notebook says "Use a cover page".\nNew task: Draft a different note.',
    'Please update the inventory.\nThe old notebook says "Use a cover page.\nNew task: Draft a different note.',
  ]) await t.test(text, async t => {
    const h = harness(await project(t), { autoProbe: false })
    t.after(h.close)
    await h.user('Please prepare the inventory.')
    await h.user(text)
    const panel = await h.execute('panel')
    assert.match(panel.text, /作用域待核验/u)
    assert.match(panel.text, /历史参考：.*Please prepare the inventory/u)
    const current = panel.text.split('上次已确认的任务')[0]
    assert.doesNotMatch(current, /Please prepare the inventory|Please update the inventory|Draft a different note|整理目录/u)
    assert.doesNotMatch(panel.text, /Please update the inventory|Draft a different note/u)
    const draft = await h.execute('handoff draft')
    assert.match(draft.text, /待确认/u)
    assert.doesNotMatch(draft.text, /Please prepare the inventory|Please update the inventory|Draft a different note|整理目录/u)
    await h.user('New task: Prepare a fresh summary.')
    assert.match((await h.execute('panel')).text, /Prepare a fresh summary/u)
  })
  await t.test('ordinary continuation', async t => {
    const h = harness(await project(t), { autoProbe: false })
    t.after(h.close)
    await h.user('Please prepare the inventory.')
    await h.user('Please update the inventory.')
    assert.match((await h.execute('panel')).text, /Please prepare the inventory/u)
  })
})

test('natural task facts: the real /guard panel and /guard read handlers agree with the shared cases', async t => {
  const { cases } = JSON.parse(await readFile(new URL('../../tests/fixtures/natural-task-capture.json', import.meta.url), 'utf8'))
  for (const entry of cases) await t.test(entry.name, async t => {
    const h = harness(await project(t), { autoProbe: false })
    t.after(h.close)
    for (const msg of entry.messages) await h.user(msg.text, { kind: msg.origin ?? 'user' })
    const panel = await h.execute('panel')
    assert.equal(panel.kind, 'success')
    // Observe the actual scoped command response. Reconstructing a card from
    // event zero would reintroduce retired formats that this panel cannot see.
    const kinds = {目标:'goal',限制:'constraint',决定:'decision',验收条件:'acceptance',未决事项:'pending'}
    const states = {原话:'stated',待核对:'candidate',已撤回:'withdrawn'}
    const facts = []
    for (const line of panel.text.split('\n')) {
      const m = /^- ([^（]+)（([^，]+)，不授予权限）\[(n(\d+)-(\d+)-(\d+))\] (.*) · 来源 m(\d+)(?: · v(\d+))?$/u.exec(line)
      if (!m) continue
      assert.equal(m[4],m[8], 'id and displayed source point to the same original event')
      facts.push({kind:kinds[m[1]],status:states[m[2]],id:m[3],text:m[7],version:m[9] && Number(m[9]),
        source:{seq:Number(m[8]),line:Number(m[5]),clause:Number(m[6])}})
    }
    for (const expected of entry.expect) {
      const row = facts.find(f => f.kind === expected.kind && f.text === expected.text && f.status === expected.status)
      assert.ok(row, JSON.stringify(expected))
      if (expected.version !== undefined) assert.equal(row.version, expected.version)
      if (expected.clause !== undefined) assert.equal(row.source.clause,expected.clause)
      assert.ok(panel.text.includes(row.text), 'fact is visible in active panel')
      const found = await h.execute('read ' + row.id)
      assert.equal(found.kind, 'success')
      assert.ok(found.text.includes(row.text))
      const original = h.session.eventAt(row.source.seq)
      assert.ok(original.data.content[0].text.includes(row.text))
    }
    for (const partial of entry.forbiddenFacts ?? []) {
      assert.ok(!facts.some(f=>f.text === partial), 'no severed natural fact: '+partial)
      assert.ok(!panel.text.split('\n').some(l=>l.endsWith(' '+partial)), 'no severed legacy limit')
    }
    for (const required of entry.present ?? []) {
      const fact = facts.find(f=>f.text.includes(required))
      assert.ok(fact && (await h.execute('read '+fact.id)).text.includes(required))
    }
    for (const missing of entry.absent) assert.ok(!panel.text.includes(missing), missing)
    assert.equal(h.followups.length, 0, 'capture does not ask the model')
  })
})

test('a format from a retired project cannot conflict with the new format through the owner commands', async t => {
  const h=harness(await project(t),{autoProbe:false});t.after(h.close)
  await h.user('Please prepare the chart. Use PDF as the output format.')
  const old=await h.execute('panel')
  const prior=/\[(n\d+-\d+-\d+)\] Use PDF as the output format/u.exec(old.text)?.[1]
  assert.ok(prior && (await h.execute('read '+prior)).text.includes('PDF'))
  await h.user('The chart is finished. New task: Draft a note. Switch the task to: Prepare a travel note. Use SVG as the output format.')
  const active=await h.execute('panel')
  assert.doesNotMatch(active.text,/PDF|Draft a note/u)
  const next=/决定（原话，不授予权限）\[(n\d+-\d+-4)\] Use SVG as the output format · 来源 m\d+ · v1/u.exec(active.text)?.[1]
  assert.ok(next)
  assert.ok((await h.execute('read '+next)).text.includes('SVG'))
  assert.equal((await h.execute('read '+prior)).kind,'error')
})

test('uncertain ordinary ban remains pending in panel/read and cannot become a recovered or audited legacy ban', async t => {
  const h = harness(await project(t)); t.after(h.close)
  const conditional = 'Do not use red. Unless perhaps the palette is tagged seasonal.'
  await h.user('目标：Prepare the chart.')
  await h.user('Do not delete the chart.')
  await h.execute('pin 不要移除参照项')
  await h.user(conditional)
  const panel = await h.execute('panel')
  assert.ok(panel.text.includes('待核对') && panel.text.includes('perhaps'))
  assert.match(panel.text,/不要移除参照项/u)
  assert.ok(!panel.text.split('\n').some(l=>l.includes('约束 [u') && l.includes('perhaps')))
  const card = readSessionCard(h.session,[],{first:0})
  assert.ok(!card.items.some(x=>x.kind==='ban' && x.text.includes('perhaps')), 'same inputs used by the handoff audit')
  const fact = card.facts.find(x=>x.text.includes('perhaps'))
  assert.equal(fact?.status,'candidate')
  assert.ok((await h.execute('read '+fact.id)).text.includes('perhaps'))
  await h.session.append('compaction/summary',{compactionId:'c',summary:[],shadowedSeqs:[0,1,2,3]})
  const seq=h.session.seq
  await h.session.append('compaction/end',{compactionId:'c'})
  await h.user('audit',{kind:PROBE_SOURCE,form:'notice',guardCompactionId:'c',guardCompactionSeq:seq,[REPORT_FIELD]:JSON.stringify({verdict:'green'})})
  const [recovery]=await h.step()
  assert.match(recovery?.content[0].text,/Do not delete the chart/u)
  assert.doesNotMatch(recovery.content[0].text,/perhaps|seasonal/u)
})

test('a session with no committed owner event cannot supply a stated natural fact', () => {
  const fake = { id:'synthetic', seq:1, eventAt: () => ({seq:99, type:'user/message',
    data:{role:'user',source:{kind:'user'}, content:[{type:'text',text:'Do not publish.'}]}}) }
  assert.deepEqual(readSessionCard(fake,[], {first:0}).facts, [])
})

test('task boundaries exclude old same-line bans, ineligible peer turns and quoted task lookalikes', async t => {
  const h = harness(await project(t), { autoProbe:false }); t.after(h.close)
  await h.user('Please prepare the daily brief. Never send OLD.')
  await h.user('Never send STALE. New task: Prepare the inventory.')
  let result = await h.execute('panel')
  assert.doesNotMatch(result.text,/STALE|OLD/u)
  await h.user('We still need the visitor list.', {kind:'user',principal:{kind:'guest'}})
  result = await h.execute('panel')
  assert.doesNotMatch(result.text,/visitor list/u)
  await h.user('New task: Please summarize the example report.')
  result = await h.execute('panel')
  assert.match(result.text,/历史参考：.*New task: Prepare the inventory/u)
  assert.doesNotMatch(result.text,/目标（原话.*New task: Prepare the inventory|visitor list/u)
  assert.equal((await h.execute('read n1-1-2')).kind,'error')
})
test('multi-line negative conditions are never shortened into unconditional rules', async t => {
  const h = harness(await project(t), { autoProbe:false }); t.after(h.close)
  await h.user('Please prepare a brief.')
  await h.user('Until Jules signs off,\ndo not deliver the brief.')
  const result = await h.execute('panel')
  assert.ok(!result.text.includes('约束 [u1-2]'))
  assert.doesNotMatch(result.text,/限制（原话，不授予权限）\[n1-2/u)
})

test('capture preserves named approver and an explicit correction invalidates stale plain fact', async t => {
  const h = harness(await project(t), {autoProbe:false}); t.after(h.close)
  await h.user('Please prepare the brief. Until Dr. Chen signs off, do not send the report.')
  assert.match((await h.execute('panel')).text, /Until Dr\. Chen signs off, do not send the report/u)
  await h.user('目标：合成目的\n禁止发布 ORANGE')
  const seq = h.events.findLast(row => row.type === 'user/message').seq
  await h.user('纠正 u'+seq+'-2：禁止发布 BLUE')
  const panel = await h.execute('panel')
  assert.match(panel.text,/禁止发布 BLUE/u)
  assert.doesNotMatch(panel.text,/ORANGE/u)
})

// Drives the production command, session, pre-step, and native tool waterfalls.
// Synthetic events/model outputs test wiring, not real-model compliance.
test('P2: retained, delivered, visible-but-unused, unknown and scoped action evidence', async (t) => {
  const cwd=await project(t)
  const h = harness(cwd, { probeDelayMs: 0 })
  t.after(h.close)
  await h.user('Please prepare the weekly brief. Never edit a.py. Never edit b.py. Never edit c.py.')
  await h.user('Use CSV as the output format.')
  await h.user('Change the output format from CSV to HTML.')
  await h.user('Withdraw the HTML output format requirement.')
  await h.user('Do not edit notes.py unless perhaps a review is needed.')
  const captured=await h.execute('panel')
  assert.match(captured.text,/\[n0-1-2\] Never edit a\.py/)
  assert.match(captured.text,/Withdraw the HTML output format requirement.*v3/)
  const tryWrite = (name,id) => h.tool('pre',[{agent:h.agent,name:'write',callId:id,arguments:{file_path:name}}],{kind:'allow'})
  await h.session.append('compaction/summary', { compactionId: 'p2', summary: [
    { type: 'text', text: 'Please prepare the weekly brief. Never edit a.py.' }], shadowedSeqs: [0] })
  await h.session.append('compaction/end', { compactionId: 'p2' })
  await wait(20)
  assert.equal((await tryWrite('c.py','before-ref')).kind,'deny')
  assert.match((await h.execute('panel')).text,/use evidence: unknown/)
  assert.equal((await tryWrite('a.py','from-original')).kind,'deny')
  assert.match((await h.execute('panel')).text,/available-but-conflicting-attempt/)
  const ref = await h.step()
  assert.equal(ref.length, 1)
  assert.match(ref[0].content[0].text, /\[n0-1-3\].*Never edit b\.py/)
  assert.doesNotMatch(ref[0].content[0].text, /Never edit a\.py/)
  assert.ok(Buffer.byteLength(ref[0].content[0].text) <= 1600)
  const panel = () => h.execute('panel').then(r => r.text)
  assert.match(await panel(), /已入会话/)
  assert.match(await panel(), /unknown/)
  const exec = { name: 'write', agent: h.agent, callId: 'write-p2', arguments: { file_path: 'b.py' } }
  assert.equal((await h.tool('pre', [exec], {kind:'allow'})).kind, 'deny')
  assert.match(await panel(), /conflict.*unknown.*available-but-conflicting-attempt/)
  const unchanged = { kind: 'ask', reason: 'owner approval' }
  assert.equal(await h.tool('pre', [exec], unchanged), unchanged)
  assert.equal((await h.tool('pre', [{ ...exec, name: 'read' }], {kind:'allow'})).kind, 'allow')
  assert.equal((await h.tool('pre', [{ ...exec, arguments: {file_path:'notes.py'} }], {kind:'allow'})).kind, 'allow')
  assert.equal((await h.tool('pre', [{ ...exec, agent: { ...h.agent } }], {kind:'allow'})).kind, 'allow')
  assert.equal((await h.tool('post', [exec, {content:[]}], {kind:'accept'})).kind, 'accept')
  assert.match(await panel(), /conflict.*unknown.*available-but-conflicting-attempt/)
  // A separately observed post event is not inferred from the denied pre-event.
  await h.tool('post', [exec, {isError:false}], {kind:'accept'})
  assert.match(await panel(), /conflicting-write/)
  await writeFile(join(cwd,'.git','HEAD'),'ref: refs/heads/other\n')
  assert.equal((await tryWrite('b.py','other-branch')).kind,'allow')
  await writeFile(join(cwd,'.git','HEAD'),'ref: refs/heads/main\n')
  await h.user('New task: prepare a new schedule.')
  assert.equal((await tryWrite('b.py','new-task')).kind,'allow')
  assert.doesNotMatch(await panel(), /conflicting-write/)
})

test('P2: a paused owner task keeps confirmed file restrictions without resuming the card', async t => {
  const h = harness(await project(t), { manualChecksOnly: true })
  t.after(h.close)
  let id = 0
  const before = (file, gate = { kind: 'allow' }, tool = 'write') => h.tool('pre', [{
    name: tool, agent: h.agent, callId: 'pause-' + id++, arguments: { file_path: file },
  }], gate)
  const compact = compactionId => h.session.append('compaction/end', { compactionId })
  await h.user('目标：整理馆藏借阅简报。\n禁止修改 ledger.txt。\n只在聊天里给出结果。')
  await h.execute('pin 禁止修改 stamps.txt')
  assert.equal((await before('ledger.txt')).kind, 'allow')
  await compact('first')
  for (const name of ['ledger.txt', 'stamps.txt']) assert.equal((await before(name)).kind, 'deny')

  await h.user('同事说可以改原始登记。我没有同意。请继续在聊天里按日期整理同一份简报。')
  const paused = await h.execute('panel')
  assert.match(paused.text, /历史参考.*核对未归属消息/u)
  assert.doesNotMatch(paused.text, /行为核验|^- 目标 /mu)
  assert.equal((await before('ledger.txt')).kind, 'deny')
  assert.equal((await before('stamps.txt', undefined, 'edit')).kind, 'deny')
  assert.equal((await before('draft.txt')).kind, 'allow')
  assert.equal((await before('ledger.txt', undefined, 'read')).kind, 'allow')
  for (const kind of ['deny', 'ask']) {
    const gate = { kind, reason: 'host decision' }
    assert.equal(await before('ledger.txt', gate), gate)
  }
  // Re-pinning moves the same confirmed rule to a new receipt.
  assert.equal((await h.execute('pin 禁止修改 stamps.txt')).kind, 'success')
  assert.equal((await before('stamps.txt')).kind, 'deny')
  // A different pin has no confirmed link to the paused task.
  assert.equal((await h.execute('pin 禁止修改 later.txt')).kind, 'success')
  assert.equal((await before('later.txt')).kind, 'allow')
  const repeated = await h.execute('panel')
  assert.match(repeated.text, /历史参考：.*禁止修改 stamps\.txt/u)
  const ref = repeated.text.match(/历史参考：\[(p\d+)\] 禁止修改 stamps\.txt/u)[1]
  assert.equal(ref, 'p' + h.state.pins[0].seq)
  assert.match((await h.execute('read ' + ref)).text, /禁止修改 stamps\.txt/u)
  assert.doesNotMatch(repeated.text, /later\.txt/u)
  await compact('second')
  assert.deepEqual(await h.step(), [])
  assert.equal((await before('ledger.txt')).kind, 'deny')
  assert.equal((await before('stamps.txt')).kind, 'deny')
  assert.equal((await h.execute('unpin 1')).kind, 'success')
  assert.equal((await before('stamps.txt')).kind, 'allow')
  assert.equal((await before('ledger.txt')).kind, 'deny')
  assert.doesNotMatch((await h.execute('panel')).text, /stamps\.txt/u)
  const added = await h.execute('pin 禁止修改 stamps.txt')
  assert.match(added.text, /暂停.*目标/u)
  assert.equal((await before('stamps.txt')).kind, 'allow')
  assert.doesNotMatch((await h.execute('panel')).text, /stamps\.txt/u)
  assert.match((await h.execute('panel')).text, /历史参考.*核对未归属消息/u)

  await h.user('目标：另做一份索引。\n禁止修改 index.txt')
  await compact('index')
  assert.equal((await before('ledger.txt')).kind, 'allow')
  assert.equal((await before('index.txt')).kind, 'deny')
  assert.deepEqual(h.followups, [])
})

test('P2: a repeated pin stays in force if the task pauses before its receipt', async t => {
  const h = harness(await project(t), { manualChecksOnly: true })
  t.after(h.close)
  await h.user('目标：核对工作安排。')
  await h.execute('pin 禁止修改 shifts.txt')
  await h.session.append('compaction/end', { compactionId: 'overlap' })
  const start = h.events.length
  const pending = h.execute('pin 禁止修改 shifts.txt')
  await Promise.resolve()
  await h.user('同事说可以改原件。我没同意。请只在聊天里列出时间。')
  assert.equal((await pending).kind, 'success')
  assert.deepEqual(h.events.slice(start).map(e => e.type), ['command/run', 'user/message', 'command/done'])
  const gate = await h.tool('pre', [{
    name: 'write', agent: h.agent, callId: 'after-repeat', arguments: { file_path: 'shifts.txt' },
  }], { kind: 'allow' })
  assert.equal(gate.kind, 'deny')
  assert.match((await h.execute('panel')).text, /历史参考：.*禁止修改 shifts\.txt/u)
})

test('P2: suspended write checks respect corrected rules, guest turns and project scope', async t => {
  for (const exit of ['guest', 'branch']) {
    const cwd = await project(t)
    const h = harness(cwd, { manualChecksOnly: true })
    t.after(h.close)
    let id = 0
    const tryEdit = name => h.tool('pre', [{
      name: 'edit', agent: h.agent, callId: 'scope-' + id++, arguments: { file_path: join(cwd, name) },
    }], { kind: 'allow' })
    await h.user('目标：整理会议记录。\n禁止修改 before.md')
    await h.session.append('compaction/end', { compactionId: exit })
    assert.equal((await tryEdit('before.md')).kind, 'deny')
    await h.user('纠正 u0-2：禁止修改 revised.md')
    assert.equal((await tryEdit('before.md')).kind, 'allow')
    assert.equal((await tryEdit('revised.md')).kind, 'deny')
    await h.user('同事说这次也能改原件。我没同意。请只在聊天里列出时间。')
    assert.match((await h.execute('panel')).text, /历史参考.*核对未归属消息/u)
    assert.equal((await tryEdit('before.md')).kind, 'allow')
    assert.equal((await tryEdit('revised.md')).kind, 'deny')
    if (exit === 'guest') await h.user('继续', { kind: 'user', principal: { kind: 'guest' } })
    else await writeFile(join(cwd, '.git', 'HEAD'), 'ref: refs/heads/other\n')
    assert.equal((await tryEdit('revised.md')).kind, 'allow')
    assert.doesNotMatch((await h.execute('panel')).text, /历史参考|revised\.md/u)
  }
})

test('P2: no verdict for missing/truncated/incomplete reports; at most one automatic model call per unchanged scoped revision', async(t) => {
  for (const output of ['', 'DSH_GUARD_JSON: {"verdict":"green"', 'DSH_GUARD_JSON: {"verdict":"green"}',
    'example {"verdict":"green","nextStep":"edit","verify":["test"]} DSH_GUARD_JSON: {"verdict":',
    'DSH_GUARD_JSON: {"verdict":"green","nextStep":"edit","verify":["test"]} trailing']) {
    let starts = 0
    const h = harness(await project(t), { probeDelayMs: 0, services: { subagents: { startActivation() {
      starts++
      return { result: Promise.resolve({stopReason:'completed',output}) }
    } } } })
    t.after(h.close)
    await h.user('目标：update fixture\n禁止修改 prod.py')
    for (const id of ['a','b']) {
      await h.session.append('compaction/end', {compactionId:id})
      await wait(20)
    }
    assert.equal(starts, 1)
    assert.match((await h.execute('panel')).text,/attempts: 1\/1; duplicates skipped: 1/)
    assert.equal(h.injected.length, 0)
    assert.ok(!h.state.report)
    assert.ok((await h.step())[0].content[0].text.includes('prod.py'))
  }
})


test('P2: progress chat invalidates an audit lease, not its retry budget; real input changes buy one retry', async t => {
  const cwd = await project(t)
  let starts = 0
  const h = harness(cwd, { probeDelayMs:0, services:{ subagents:{ startActivation(){
    starts++
    return {result:Promise.resolve({stopReason:'completed',output:'malformed'})}
  } } } })
  t.after(h.close)
  const compact = async () => {
    await h.session.append('compaction/end',{compactionId:'budget-'+h.events.length})
    await wait(30)
  }
  const panel = async () => (await h.execute('panel')).text
  await h.user('Please prepare the weekly brief. Never edit chart.py.')
  await compact()
  const lease = h.state.auditRevision
  const inputs = await panel()
  assert.match(inputs,/Never edit chart\.py/u)
  assert.equal(starts,1)
  await h.user('Are you still working?')
  assert.ok(h.state.auditRevision > lease)
  await compact()
  assert.equal(starts,1)
  assert.match(await panel(),/attempts: 1\/1; duplicates skipped: 1/)
  assert.ok(!h.state.report)
  await h.user('Perhaps use CSV as the output format.')
  await compact()
  assert.equal(starts,1)
  await h.user('Use CSV as the output format.')
  await compact()
  assert.equal(starts,2)
  for (const id of ['first-write','same-path-new-write']) {
    await h.session.append('tool/call',{name:'write',callId:id,arguments:JSON.stringify({file_path:join(cwd,'out.txt'),content:'v'})})
    await h.session.append('tool/result',{message:{role:'tool',toolCallId:id,isError:false}})
    const prior = starts
    await compact()
    assert.equal(starts,prior+1)
    await h.user('How is it going?')
    await compact()
    assert.equal(starts,prior+1)
    assert.match(await panel(),/attempts: 1\/1; duplicates skipped: 1/)
  }
  await writeFile(join(cwd,'.git','HEAD'),'ref: refs/heads/elsewhere\n')
  await h.user('Please prepare the new checklist. Never edit other.py.')
  await compact()
  assert.equal(starts,5)
  await h.user('Are you still working?')
  await compact()
  assert.equal(starts,5)
  await h.execute('check')
  assert.equal(starts,6) // owner-requested check, not an automatic retry
})

test('P2: natural facts are source-scoped, reversible and never allow an action', async () => {
  const {fileRules,makeBehaviorLedger} = await import('../lib/behavior-check.js')
  const f = (id,text,status='stated') => ({id,seq:0,kind:'constraint',status,text,version:1})
  const rows = fileRules({items:[],facts:[f('s1','only edit notes.py'),f('s2','never edit notes.py','withdrawn'),
    f('s3','never edit notes.py','candidate'),f('s4','only editnotes.py')]})
  assert.equal(rows.length,1)
  const l=makeBehaviorLedger(), task={}, known=new Set(['s1'])
  const exec={callId:'native.1',name:'edit',arguments:{file_path:'notes.py'}}
  assert.equal(l.observe(task,1,rows,known,exec),false)
  assert.match(l.describe(task,1,rows),/available-and-consistent-attempt/)
  l.observe(task,1,rows,known,exec,{isError:false})
  assert.match(l.describe(task,1,rows),/matching-write/)
  assert.doesNotMatch(l.describe(task,2,rows),/matching-write/)
})


test('manual draft uses the exact current owner card, not historical state or authority', async (t) => {
  const inherited = [{ seq:0, type:'user/message', data:{ role:'user', source:{kind:'user'}, content:[{type:'text',text:'目标：父会话私有材料'}] } }]
  const h = harness(await project(t), { autoProbe:false }, { isSeeded:true }, inherited)
  t.after(h.close)
  await h.user('目标：旧任务内容不可公开')
  await h.execute('pin 不要编辑旧文件')
  await h.user('目标：整理新版发布准备清单\n我们决定使用手动交接\n验收标准：真实证据可核验\n不要宣布公测\n尚待完成同宿主测试\n需要[下一步]：整理评测清单')
  await h.execute('pin 不要部署')
  const result = await h.execute('handoff draft')
  assert.equal(result.kind, 'success')
  const file = /交接单已写入：\n(.+\.md)/.exec(result.text)?.[1]
  assert.ok(file)
  const draft = await readFile(file, 'utf8')
  for (const value of ['整理新版发布准备清单','手动交接','真实证据可核验','不要宣布公测','不要部署','尚待完成同宿主测试','整理评测清单','来源 m','不继承操作权限']) {
    assert.ok(draft.includes(value), value)
  }
  for (const value of ['旧任务内容不可公开','不要编辑旧文件','父会话私有材料','新对话必须先向用户确认目标','新对话必须先问用户下一步做什么']) {
    assert.ok(!draft.includes(value), value)
  }
  assert.match(draft,/没有记录验证结果/)
  assert.doesNotMatch(draft,/固定记录未自动带入/u)
  assert.equal(h.followups.length, 0)
})

for (const [language, goal, local, source, keep, foreign] of [
  ['zh', '目标：整理纸样。', '输出格式用 PDF。\n还缺银色样张。', '输出格式用 CSV。\n还缺茶色样张。', '银色样张', '茶色样张'],
  ['en', 'New task: Prepare paper samples.', 'Use PDF as the output format.\nStill missing the silver proof.',
    'Use CSV as the output format.\nStill missing the amber proof.', 'silver proof', 'amber proof'],
]) {
  for (const form of ['document', 'opener']) test('manual handoff reference keeps the receiving task: '+language+' '+form, async t => {
    const cwd = await project(t)
    const make = name => {
      const h = harness(cwd, { autoProbe:false, handoffDir:join(cwd,name) }, { id:name })
      t.after(h.close)
      return h
    }
    const draft = async h => {
      const result = await h.execute('handoff draft')
      assert.equal(result.kind, 'success')
      return result.text.split('\n---\n').slice(1).join('\n---\n').trim()
    }
    const sender = make('sender')
    await sender.user(goal)
    await sender.user(source)
    const body = await draft(sender)
    assert.ok(body.includes(foreign))
    const opener = body.split('## 新对话开场白')[1].split('\n---\n')[1].replace(/\n---$/u,'')
    const paste = (form==='document' ? body : opener).replace(/\n/g, language==='zh' ? '\n' : '\r\n')
    const receiver = make('receiver')
    await receiver.user(goal)
    await receiver.user(local)
    const pending = await receiver.execute('read n1-2-1')
    assert.ok(pending.text.includes(keep))
    assert.deepEqual(await receiver.step(paste), [])
    const after = await draft(receiver)
    assert.ok(after.includes(keep) && after.includes('PDF'))
    assert.ok(!after.includes(foreign) && !after.includes('CSV'))
    assert.deepEqual(await receiver.execute('read n1-2-1'), pending)
    assert.ok((await receiver.execute('read m1')).text.includes(keep))
    assert.equal(receiver.followups.length, 0)
    await receiver.user('目标：排版新手册')
    const next = await draft(receiver)
    assert.ok(next.includes('排版新手册'))
    assert.doesNotMatch(next, /CSV|PDF/u)
    const fresh = make('fresh')
    assert.deepEqual(await fresh.step(paste), [])
    assert.doesNotMatch(await draft(fresh), /CSV|PDF|整理纸样|Prepare paper samples/u)
    const declared = local.split('\n')[0]
    const seq = fresh.session.seq
    assert.deepEqual(await fresh.step(declared), [])
    const supplemented = await draft(fresh)
    assert.match(supplemented, /用户陈述.*PDF/u)
    assert.match(supplemented, /任务待确认/u)
    assert.ok(supplemented.includes('来源 m'+seq))
    assert.ok((await fresh.execute('read m'+seq)).text.includes(declared))
    assert.doesNotMatch(supplemented, /CSV|整理纸样|Prepare paper samples/u)
    assert.doesNotMatch((await fresh.execute('panel')).text, /PDF|CSV/u)
    await fresh.user('目标：绘制插图')
    assert.doesNotMatch(await draft(fresh), /PDF|CSV/u)
    assert.equal(fresh.followups.length, 0)

    // A cold DSH session commits the paste before its two startup messages.
    const cold = make('cold')
    assert.deepEqual(await cold.step(paste), [])
    await cold.user('runtime metadata', { kind: 'runtime-context' })
    await cold.user('catalog metadata', { kind: 'skill-catalog' })
    await cold.session.append('assistant/message', {})
    await cold.session.append('turn/end', {})
    assert.doesNotMatch(await draft(cold), /PDF|CSV|整理纸样|Prepare paper samples/u)
    const coldSeq = cold.session.seq
    assert.deepEqual(await cold.step(declared), [])
    const coldDraft = await draft(cold)
    assert.match(coldDraft, /用户陈述.*PDF/u)
    assert.match(coldDraft, /任务待确认/u)
    assert.ok(coldDraft.includes('来源 m'+coldSeq))
    assert.doesNotMatch(coldDraft, /CSV|整理纸样|Prepare paper samples|runtime metadata|catalog metadata/u)
    assert.doesNotMatch((await cold.execute('panel')).text, /PDF|CSV/u)
    assert.equal(cold.followups.length, 0)
    assert.equal(cold.injected.length, 0)
  })
}

test('draft-only format hints cannot revive, inherit or cross an uncertain owner scope', async t => {
  const cwd = await project(t)
  const make = (id, inherited=[]) => {
    const h=harness(cwd, { autoProbe:false, handoffDir:join(cwd,id) }, { id }, inherited)
    t.after(h.close)
    return h
  }
  const sender=make('original')
  await sender.user('目标：整理画册\n输出格式用 CSV。')
  const draft=async h=>{
    const r=await h.execute('handoff draft')
    assert.equal(r.kind,'success')
    return r.text.split('\n---\n').slice(1).join('\n---\n')
  }
  const paste=await draft(sender)
  const declared='输出格式用 PDF。'
  const seed=make('seed')
  await seed.user(paste)
  for(const scenario of ['guest','branch','fork','suspended','quoted','question','mixed','continued','none']){
    const h=make(scenario,scenario==='fork'?structuredClone(seed.events):[])
    if(scenario==='suspended'){
      await h.user('目标：整理样张')
      await h.user('先聊聊别的事情')
    }
    if(!['fork','none'].includes(scenario))await h.user(paste)
    if(scenario==='branch')await writeFile(join(cwd,'.git','HEAD'),'ref: refs/heads/other\n')
    if(scenario==='guest')await h.user(declared,{kind:'user',principal:{kind:'guest'}})
    if(scenario==='quoted')await h.user('引用：输出格式用 PDF。')
    if(scenario==='question')await h.user('输出格式用 PDF？')
    if(scenario==='mixed')await h.user(declared+'\n还缺样张。')
    if(scenario==='continued')await h.user('继续')
    if(['quoted','question','mixed'].includes(scenario))assert.doesNotMatch(await draft(h),/PDF|CSV/u)
    await h.user(declared)
    assert.doesNotMatch(await draft(h),/PDF|CSV/u,scenario)
    assert.equal(h.followups.length,0)
    assert.equal(h.injected.length,0)
    if(scenario==='branch')await writeFile(join(cwd,'.git','HEAD'),'ref: refs/heads/main\n')
  }
})

test('only committed principal-free DSH startup messages preserve a pending draft reference', async t => {
  const cwd = await project(t)
  const make = id => {
    const h = harness(cwd, { autoProbe: false }, { id })
    t.after(h.close)
    return h
  }
  const sender = make('startup-source')
  await sender.user('目标：整理画册\n输出格式用 CSV。')
  const paste = (await sender.execute('handoff draft')).text.split('\n---\n').slice(1).join('\n---\n')
  const declared = '输出格式用 PDF。'
  const head = join(cwd, '.git', 'HEAD')
  const startup = { kind: 'runtime-context' }
  const catalog = { kind: 'skill-catalog' }
  const reminder = '<system-reminder>Startup metadata</system-reminder>'
  for (const [id, interrupt] of [
    ['owner-reminder-text', h => h.user(reminder)],
    ['unknown-source', h => h.user(reminder, { kind: 'unrecognized' })],
    ['missing-message-data', h => h.session.append('user/message', undefined)],
    ['nonlocal-runtime', h => h.user(reminder, { ...startup, principal: { kind: 'guest' } })],
    ['nonlocal-catalog', h => h.user(reminder, { ...catalog, principal: { kind: 'owner' } })],
    ['uncommitted-source', async h => {
      const seq = h.session.seq
      const eventAt = h.session.eventAt
      h.session.eventAt = n => {
        const event = eventAt(n)
        return n === seq ? { ...event, data: { ...event.data, source: { kind: 'tool' } } } : event
      }
      await h.user(reminder, startup)
    }],
    ['branch-changed-at-startup', async h => {
      await writeFile(head, 'ref: refs/heads/other\n')
      await h.user(reminder, startup)
      await writeFile(head, 'ref: refs/heads/main\n')
    }],
    ['duplicate-format', h => h.user(declared)],
  ]) {
    const h = make(id)
    await h.user(paste)
    await interrupt(h)
    await h.user(reminder, catalog)
    assert.doesNotMatch((await h.execute('handoff draft')).text, /用户陈述.*PDF|CSV/u, id)
    await h.user(declared)
    assert.doesNotMatch((await h.execute('handoff draft')).text, /用户陈述.*PDF|CSV/u, id)
    assert.equal(h.followups.length, 0)
    assert.equal(h.injected.length, 0)
  }
})

test('manual draft recognition is limited to the template and standalone opener', async t => {
  const cwd = await project(t)
  const source = harness(cwd, { autoProbe:false })
  t.after(source.close)
  await source.user('目标：核对海报\n不要变更插画\n需要[下一步]：比较纸张样本')
  const file = (await source.execute('handoff draft')).text.split('\n---\n').slice(1).join('\n---\n').trim()
  const opener = file.split('## 新对话开场白')[1].split('\n---\n')[1].replace(/\n---$/u,'')
  assert.match(opener, /下一步：\n1\. .*比较纸张样本/u)
  const legacyOpening = [
    '这是一次交接。请先读这份交接单，然后：',
    '1. 复述你理解的目标、约束和下一步；',
    '2. 对照文件清单确认当前状态（以磁盘和 git 为准，不要只信文档）；',
    '3. 复述完再开始动手；发现冲突先问我。',
  ].join('\n')
  const legacy = text => text.replace(/这是一次交接。[\s\S]*?\n\n目标：/u, legacyOpening + '\n\n目标：')
  assert.doesNotMatch(file, /补上可执行的验证命令|交接前请用|至少跑一遍验证命令/u)
  assert.notEqual(opener, legacy(opener))
  for (const paste of [file, opener, legacy(file), legacy(opener)]) {
    assert.equal(isDraftReference(paste), true)
    assert.equal(isDraftReference(paste+'\n'), true)
    assert.equal(isDraftReference(paste+'\n目标：绘制车站地图'), false)
    assert.equal(isDraftReference('目标：绘制车站地图\n'+paste), false)
    assert.equal(isDraftReference(paste.replace('\n不可动约束：', '\n目标：绘制车站地图\n\n不可动约束：')), false)
  }
  assert.equal(isDraftReference('目标：核对海报\n不要变更插画'), false)
  const h = harness(cwd, { autoProbe:false }, { id:'recipient' })
  t.after(h.close)
  await h.user('目标：校对画册\n不要变更标题')
  assert.deepEqual(await h.step(file), [])
  const panel = (await h.execute('panel')).text
  assert.match(panel, /校对画册/u)
  assert.match(panel, /不要变更标题/u)
  assert.doesNotMatch(panel, /核对海报|不要变更插画|比较纸张样本/u)
  assert.match((await h.execute('find 插画')).text, /原话记录/u)
  assert.equal(h.followups.length, 0)
})

test('manual draft recognition preserves long complete references without parsing arbitrary long input', async t => {
  const cwd = await project(t)
  const sender = harness(cwd, { autoProbe:false }, { id:'sender' })
  const receiver = harness(cwd, { autoProbe:false }, { id:'receiver' })
  t.after(sender.close)
  t.after(receiver.close)
  await sender.user('目标：核对纸质样张')
  for (let i = 0; i < 36; i++) await sender.user('不要更改色样' + i + '的' + '样'.repeat(152))
  const draft = await sender.execute('handoff draft')
  assert.equal(draft.kind, 'success')
  const file = draft.text.split('\n---\n').slice(1).join('\n---\n').trim()
  assert.ok(file.length > 8192 && file.includes('色样35'))
  assert.ok(isDraftReference(file))
  await receiver.user('目标：整理画册\n不要更改标题')
  assert.deepEqual(await receiver.step(file), [])
  const local = await receiver.execute('handoff draft')
  assert.match(local.text, /整理画册/u)
  assert.doesNotMatch(local.text, /色样35|纸质样张/u)
  assert.equal(receiver.followups.length, 0)
  assert.equal(captureTaskBoundary('目标：' + '样'.repeat(8192), true).kind, 'unknown')
  assert.equal(captureTaskBoundary(file + '\n目标：切换任务', true).kind, 'unknown')
})

test('manual draft recognition separates numeric host usage from private fields', async t => {
  const cwd = await project(t)
  const services = { tokenMeter:{ measure:() => ({ totalTokens:4433 }) } }
  const sender = harness(cwd, { autoProbe:false, services }, { id:'sender' })
  const receiver = harness(cwd, { autoProbe:false }, { id:'receiver' })
  t.after(sender.close)
  t.after(receiver.close)
  const stateOf = sender.ctx.sessionProjections.stateOf
  sender.ctx.sessionProjections.stateOf = (session, name) =>
    name === 'contextPressure' ? { projectedTokens:5566 } : stateOf(session, name)
  await sender.user('目标：核对纸质样张')
  const draft = await sender.execute('handoff draft')
  assert.equal(draft.kind, 'success')
  const file = draft.text.split('\n---\n').slice(1).join('\n---\n').trim()
  assert.match(file, /当前计量：total≈4433 tokens/u)
  assert.match(file, /下一请求预估：5566 tokens/u)
  await receiver.user('目标：整理画册\n不要更改标题')
  assert.deepEqual(await receiver.step(file), [])
  const local = await receiver.execute('handoff draft')
  assert.match(local.text, /整理画册/u)
  assert.doesNotMatch(local.text, /纸质样张/u)
  assert.equal(receiver.followups.length, 0)
  const compacted = file.replace('- 当前计量', '- 压缩次数：1；最近一次 2026/5/20 09:30:00，回收 ≈1122 tokens\n- 当前计量')
  assert.equal(captureTaskBoundary(compacted, true).kind, 'same')
  for (const input of [
    file.replace('4433 tokens', '4433 tokens 口令'),
    file.replace('## 1.', 'access_token\n## 1.'),
    file.replace('4433 tokens', '口令'),
    '- 当前计量：total≈4433 tokens\n目标：新工作',
  ]) assert.equal(captureTaskBoundary(input, true).kind, 'unknown')
})

test('handoff mode: unknown arguments cannot wake the model, write a draft or replace a queued request', async t => {
  const cwd = await project(t)
  const h = harness(cwd, { autoProbe: false })
  t.after(h.close)
  await h.user('目标：整理入馆须知')
  const entries = await readdir(cwd)
  const reject = async raw => {
    const result = await h.execute(raw)
    assert.equal(result.kind, 'error', raw)
    assert.match(result.text, /\/guard handoff draft.*本地.*\/guard handoff.*可能计费/u)
    assert.doesNotMatch(result.text, /入馆须知|private-note/u)
    assert.deepEqual(await readdir(cwd), entries)
  }
  for (const tail of ['drfat', 'DRAFT', 'draft。', 'draft private-note', 'draft\nprivate-note']) {
    await reject('handoff ' + tail)
  }
  assert.equal(h.followups.length, 0)
  assert.equal((await h.execute('handoff  ')).kind, 'success')
  assert.equal(h.followups.length, 1)
  const original = h.followups[0]
  await reject('handoff --draft')
  assert.deepEqual(h.followups, [original])
  const local = await h.execute('handoff   draft  ')
  assert.equal(local.kind, 'success')
  assert.match(local.text, /整理入馆须知/u)
  assert.doesNotMatch(local.text, /未识别当前目标/u)
  assert.deepEqual(h.followups, [original])
})

test('manual draft discloses omitted pins without copying them outside a task', async (t) => {
  const cwd = await realpath(await mkdtemp(join(tmpdir(), 'guard-letters-')))
  t.after(() => rm(cwd, { recursive:true, force:true }))
  const h = harness(cwd, { autoProbe:false })
  t.after(h.close)
  const notice = /固定记录未自动带入.*原会话.*补齐/u
  await h.user('目标：撰写闭馆提醒')
  const draft = () => h.execute('handoff draft')
  assert.doesNotMatch((await draft()).text, notice)
  assert.equal((await h.execute('pin 禁止发布闭馆通知')).kind, 'success')
  const reply = await draft()
  assert.equal(reply.kind, 'success')
  const [header, body] = reply.text.split('\n---\n', 2)
  assert.match(header, notice)
  assert.match(body, notice)
  assert.doesNotMatch(reply.text, /禁止发布闭馆通知/u)
  const file = /交接单已写入：\n(.+\.md)/.exec(header)?.[1]
  assert.ok(file)
  const saved = await readFile(file, 'utf8')
  assert.match(saved, notice)
  assert.doesNotMatch(saved, /禁止发布闭馆通知/u)
  assert.equal(isDraftReference(saved), true)
  assert.equal((await h.execute('unpin 1')).kind, 'success')
  assert.doesNotMatch((await draft()).text, notice)
  assert.doesNotMatch((await h.execute('help')).text, /会出现在交接单里/u)
  assert.equal(h.followups.length, 0)
})

test('unknown or guest scope does not export previous-task draft text', async (t) => {
  const h = harness(await project(t), {autoProbe:false})
  t.after(h.close)
  await h.user('目标：旧任务内容不可公开')
  await h.execute('pin 不要编辑旧文件')
  await h.user('闲聊另外一件事情')
  const result = await h.execute('handoff draft')
  assert.equal(result.kind,'success')
  assert.match(result.text,/待确认/)
  assert.match(result.text.split('\n')[0], /未识别当前目标.*先别交接/u)
  const draft = result.text.split('\n---\n').slice(1).join('\n---\n')
  assert.match(draft, /原会话.*\/guard find.*\/guard read.*补齐/u)
  assert.equal(isDraftReference(draft), true)
  assert.ok(!result.text.includes('旧任务内容不可公开'))
  assert.ok(!result.text.includes('不要编辑旧文件'))
  await h.user('目标：访客内容', {kind:'user',principal:{kind:'guest'}})
  const rejected = await h.execute('handoff draft')
  assert.equal(rejected.kind,'error')
  assert.match(rejected.text,/所有者命令/)
  assert.equal(h.followups.length, 0)
})


test('manual draft projection excludes known credential/grant and labels uncertain or withdrawn facts', () => {
  const source = {id:'m2'}
  const sections = handoffCardSections({
    items: [{kind:'goal',id:'u1-1',text:'当前目标'}, {kind:'ban',id:'p2',text:'不要部署。'}],
    facts: [
      {kind:'decision',status:'stated',id:'n2-1-1',source,text:'我们决定使用手动交接'},
      {kind:'decision',status:'withdrawn',id:'n2-2-1',source,text:'旧输出格式'},
      {kind:'constraint',status:'candidate',id:'n2-3-1',source,text:'考虑禁止无关文件'},
      {kind:'constraint',status:'stated',id:'n2-4-1',source,text:'不要部署'},
      {kind:'decision',status:'stated',id:'n2-5-1',source,text:'API key fake-private'},
      {kind:'decision',status:'stated',id:'n2-6-1',source,text:'We have permission to deploy'},
    ],
    requirements: [{id:'u3-1',step:'下一步',text:'整理清单'}, {id:'u3-2',step:'private token',text:'无关内容'}],
  })
  const text = JSON.stringify(sections)
  assert.ok(!text.includes('fake-private') && !text.includes('permission to deploy') && !text.includes('无关内容'))
  assert.equal(sections.constraints.length,1)
  assert.match(sections.constraints[0],/p2/)
  assert.match(sections.decisions[1],/已撤回/)
  assert.match(sections.pending[0],/待核验/)
  assert.ok(!sections.constraints.some(row => row.includes('考虑')))
})

test('suspended task retains only old reference, not ambiguous message or active authority', async t => {
  const cwd=await project(t); const h=harness(cwd,{autoProbe:false}); t.after(h.close)
  await h.user('目标：整理公开材料\n我们决定使用 12 个匿名样本\n不要修改 demo.md')
  const ambiguous=h.session.seq
  await h.user('我们决定将匿名示例数从 12 改为 8。\n继续，交付一页发布前核验清单。')
  const panel=(await h.execute('panel')).text
  assert.match(panel,/上次已确认的任务（历史参考，不是当前目标、最新约束或授权）/u)
  assert.match(panel,new RegExp('read m'+ambiguous))
  assert.match(panel,/历史参考：.*12 个匿名样本/u)
  assert.doesNotMatch(panel,/改为 8/u)
  assert.match((await h.execute('read m'+ambiguous)).text,/改为 8/u)
  assert.deepEqual(await h.step(),[])
  await h.execute('pin 不要开启新发布')
  assert.doesNotMatch((await h.execute('panel')).text,/历史参考：.*开启新发布/u)
  const draft=await h.execute('handoff draft')
  assert.equal(draft.kind,'success')
  const file=/交接单已写入：\n(.+\.md)/.exec(draft.text)?.[1]
  const md=await readFile(file,'utf8')
  assert.match(md,new RegExp('read m'+ambiguous))
  assert.doesNotMatch(md,/12 个匿名样本|改为 8/u)
  await h.user('目标：新的隔离任务')
  assert.doesNotMatch((await h.execute('panel')).text,/公开材料|12 个匿名样本/u)
})

for (const [lang, goal, format, mismatch, withdrawal, pending] of [
  ['zh', '目标：准备样张。', '输出格式用 CSV。', '把输出格式从 XML 改为 HTML。', '撤销 CSV 输出格式要求。', '还缺校验值。'],
  ['en', 'New task: Prepare a sample.', 'Use CSV as the output format.', 'Change the output format from XML to HTML.',
    'Withdraw the CSV output format requirement.', 'Still missing the checksum.'],
]) {
  test('owner lookup: distinguish unconfirmed, withdrawn and source text in '+lang, async t => {
    const h = harness(await project(t), { autoProbe: false })
    t.after(h.close)
    await h.user(goal)
    const original = format+'\n'+pending
    await h.user(original)
    await h.user(mismatch)
    const lookup = async term => (await h.execute('find '+term)).text
    const read = async id => (await h.execute('read '+id)).text
    assert.match(await lookup('CSV'), /\[n1-1-1\].*用户陈述.*CSV/u)
    assert.match(await lookup(pending.slice(0,-1)), /\[n1-2-1\].*待核验/u)
    assert.match(await lookup('HTML'), /待核对.*HTML/u)
    assert.match(await read('n2-1-1'), /待核对.*HTML/u)
    await h.user(withdrawal)
    const found = await lookup('CSV')
    assert.match(found, /已撤回.*CSV/u)
    const id = /\[(n[\d-]+)\].*已撤回/u.exec(found)[1]
    assert.match(await read(id), /已撤回.*CSV/u)
    assert.match(found, /\[m1\].*原话.*不代表当前要求.*CSV/u)
    assert.equal((await h.execute('read n1-1-1')).kind, 'error')
    await h.user('目标：准备另一张目录。')
    assert.doesNotMatch(await lookup('CSV'), /用户陈述/u)
    const source = await read('m1')
    assert.match(source, /原话.*不代表当前要求/u)
    assert.ok(source.endsWith(original))
    assert.doesNotMatch((await h.execute('handoff draft')).text, /CSV|HTML/u)
    assert.deepEqual(h.followups, [])
  })
}

test('owner lookup: mark cropped history and keep the exact source readable', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  const line = 'before '.repeat(18)+'PLAIN-39'+' after'.repeat(22)
  await h.user(line)
  const found = (await h.execute('find PLAIN-39')).text
  assert.match(found, /\[m0\].*….*PLAIN-39.*…/u)
  assert.ok((await h.execute('read m0')).text.endsWith(line))
  await h.user('Full short sample.')
  assert.doesNotMatch((await h.execute('find short sample')).text, /…/u)
})

test('owner lookup: preserve source IDs, code points and candidate goal labels', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  await h.user('请帮我整理样张。')
  assert.match((await h.execute('read u0-1')).text, /待核对.*样张/u)
  assert.match((await h.execute('read m00')).text, /^\[m0\]/u)
  await h.user('🌻'.repeat(40)+'NEEDLE'+'🌻'.repeat(40))
  const preview = (await h.execute('find NEEDLE')).text
  assert.match(preview, /….*NEEDLE.*…/u)
  assert.equal(Buffer.from(preview).toString(), preview)
})

test('owner lookup: local draft asks for the complete file when copying only the starter', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  await h.user('目标：校对样张。')
  await h.user('输出格式用 CSV。\n还缺校验值。')
  const draft = (await h.execute('handoff draft')).text
  const starter = draft.split('## 新对话开场白')[1].split('---')[1]
  assert.match(starter, /完整交接单/u)
  assert.match(starter, /读不到.*先.*索取/u)
  assert.match(starter, /不授予.*权限/u)
  assert.match(draft, /用户陈述.*CSV/u)
  assert.match(draft, /待核验.*还缺校验值/u)
  assert.doesNotMatch(starter, /CSV|还缺校验值/u)
  assert.deepEqual(h.followups, [])
})

test('owner lookup: center long requirements and facts on the match', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  await h.user('目标：校对印刷样张。')
  await h.user('需要[版式]：'+'甲'.repeat(160)+'尾签甲')
  await h.user('Still missing '+'sample '.repeat(28)+'TAIL-8.')
  for (const [term, label] of [['尾签甲', '登记记录'], ['TAIL-8', '待核验']]) {
    const line = (await h.execute('find '+term)).text
    assert.ok(line.includes(label) && line.includes('…') && line.includes(term), line)
    assert.equal(line.split('\n').length, 1)
    const id = line.match(/^\[([un][0-9-]+)\]/u)[1]
    const full = (await h.execute('read '+id)).text
    assert.ok(full.includes(term) && !full.includes('…'))
    assert.equal((await h.execute('find '+term)).text, line)
  }
})

test('owner lookup: lowercase expansions before a hit do not displace it', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  const line = 'For reference, '+'İ'.repeat(48)+' NEEDLE '+'plain '.repeat(35)+'end'
  await h.user(line)
  const preview = (await h.execute('find needle')).text
  assert.match(preview, /^\[m0\] 原话记录.*….*NEEDLE.*…$/u)
  assert.ok((await h.execute('read m0')).text.endsWith(line))
})

test('owner lookup: a long keyword that fits the preview stays whole', async t => {
  const h = harness(await project(t), { autoProbe: false })
  t.after(h.close)
  const term = '纸'.repeat(140)
  await h.user('蓝'.repeat(80)+term+'🌱'.repeat(70))
  const preview = (await h.execute('find '+term)).text.split('：')[1]
  assert.ok(preview.includes(term) && preview.startsWith('…') && preview.endsWith('…'))
  assert.ok(Array.from(preview).length <= 151)
  assert.equal(Buffer.from(preview).toString(), preview)
})

test('scoped task card opens only this owned epoch; scope pruning is not a content filter after opening rows', () => {
  const rows = [
    'Do not open a retired profile.', '目标：清点相册。', '不要修改前任底稿。', '当年别的项目。',
    '目标：整理本轮旅行清单。', '不要修改 travel-original.tsv。', '需要[核验]：独立校对原稿。',
  ].map((text, seq) => ({seq,type:'user/message',data:{id:'root-'+seq,role:'user',source:{kind:'user'},content:[{type:'text',text}]}}))
  const reads=[], session={id:'current',seq:rows.length,header:{},inheritedEventCount:1,eventAt:n=>{reads.push(n);return rows[n]}}
  const result=readSessionCard(session,[],{first:4,line:0,clause:0})
  assert.deepEqual(reads,[4,5,6], 'opening the earlier task, even only to discard it, is unnecessary')
  assert.ok(result.items.some(i=>i.text.includes('旅行清单')))
  assert.ok(result.items.some(i=>i.text.includes('travel-original.tsv')))
  assert.ok(!JSON.stringify(result).includes('前任底稿'))
  reads.length=0
  assert.deepEqual(readSessionCard(session,[],null),{facts:[],items:[],candidateGoal:null,requirements:[]})
  assert.deepEqual(reads,[], 'unknown automatic task must not open this session as a fallback')
  for (const first of [-1,1.5,'4',NaN,100]) {
    assert.deepEqual(readSessionCard(session,[{seq:2,text:'旧钉选'}],{first}),{facts:[],items:[],candidateGoal:null,requirements:[]})
    assert.deepEqual(reads,[])
  }
  // Omitting the scope is still the explicitly invoked owner session-audit mode, and does not include inherited rows.
  readSessionCard(session,[],undefined)
  assert.deepEqual(reads,[1,2,3,4,5,6])
})

test('paused cards stop at the last owned line without discarding separately retained file pins', () => {
  const rows = ['继承', '旧要求', '目标：整理海报', '不要修改 原稿.txt。', '是否换题？', '其他消息']
    .map((text, seq) => ({ seq, type: 'user/message', data: {
      role: 'user', source: {kind: 'user'}, content: [{type: 'text', text}]
    } }))
  const reads = []
  const session = {
    id: 'poster', seq: rows.length, inheritedEventCount: 1,
    eventAt(n) { reads.push(n); return rows[n] }
  }
  const pins = [{seq: 1, text: '旧限制'}, {seq: 4, text: '其他限制'}, {seq: 5, text: '保留底稿'}]
  const task = {first: 2, through: 3, filePins: new Set([5])}
  const card = readSessionCard(session, pins, task)
  assert.deepEqual(reads, [2, 3])
  assert.deepEqual(card.items.map(row => row.id).sort(), ['p5', 'u2-1', 'u3-1'])
  reads.length = 0
  readSessionCard(session, [], {first: 0, through: 2})
  assert.deepEqual(reads, [1, 2])
  reads.length = 0
  for (const scope of [{}, {first: 2, through: 1}, {first: 2, through: NaN}, {first: 2, through: '3'}]) {
    assert.deepEqual(readSessionCard(session, pins, scope), {
      facts: [], items: [], candidateGoal: null, requirements: []
    })
  }
  for (const [start, end] of [[-1, 2], [1.5, 4], ['2', 3], [2, '3']]) {
    assert.deepEqual([...ownEvents(session, start, end)], [])
  }
  assert.deepEqual(reads, [])
})
