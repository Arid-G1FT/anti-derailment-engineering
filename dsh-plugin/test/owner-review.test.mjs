import assert from 'node:assert/strict'
import test from 'node:test'
import * as cards from '../lib/session-card.js'
import { checkTaskCard, applyGuardEvent, initialGuardState, buildView, PROBE_SOURCE, PROBE_MARKER, REPORT_FIELD } from '../lib/core.js'
import { recoveryText, renderPanel } from '../lib/session-recovery.js'
import { fileRules, makeBehaviorLedger } from '../lib/behavior-check.js'
import { dshRows } from '../lib/transfer.js'

// Synthetic snapshots only. These data exercise pure views, never the product's
// decision path. No test calls, imports, or substitutes for the native verifier.
function sample(lines) {
  const events = lines.map((text, seq) => ({ type: 'user/message', seq, data: {
    id: 'msg-' + seq, role: 'user', source: { kind: 'user' }, content: [{ type: 'text', text }],
  } }))
  const session = { id:'sample', header:{ id:'sample' }, firstLiveSeq:0, inheritedEventCount:0,
    seq:events.length, eventAt: seq => events[seq], surface:{ nodes:[] } }
  const task = { first:0, project:'local', ...cards.captureTaskBoundary(lines[0]) }
  const card = (withdrawn = [], pins = []) => cards.readSessionCard(session, pins, { ...task, withdrawn })
  const history = id => ({ id, event:events[Number(id.split('-')[0].slice(1))], version:1 })
  const current = (...ids) => card(ids.map(history))
  const compact = { id:'test', seq:events.length, summary:{ data:{ summary:[], shadowedSeqs:events.map(e=>e.seq) } } }
  const recovery = view => recoveryText(session, view, compact, 2500) ?? ''
  return { session, events, card, history, current, recovery, task }
}

const sources = (card, file) => fileRules(card).filter(r => r.name === file).map(r => r.id)
const scope = '目标：核对文件范围'
const twins = '禁止修改 alpha.txt。禁止修改 beta.txt。'
const single = '禁止修改 alpha.txt。'

test('owner review: live sources include bans beside a goal and exclude only matching aliases', () => {
  const s = sample([scope + '。' + single + '\n' + single])
  const mixed = 'n0-1-2', alone = 'n0-2-1'
  const check = (card,...sources) => checkTaskCard(card, {
    constraints:sources.map(source => ({ text:'禁止修改 alpha.txt',source,certain:true })),
  }).missing
  assert.equal(check(s.current(alone)),1)
  assert.equal(check(s.current(mixed)),1)
  assert.equal(check(s.current(mixed,alone)),0)
  assert.equal(check(s.card()),2)
  assert.equal(check(s.card(),''),1)
  assert.equal(check(s.card(),alone,alone),1)
  assert.equal(check(s.card(),alone,mixed),0)
  assert.equal(check(s.card(),'',mixed),0)
  assert.equal(check(s.current(alone),alone),1)
  assert.equal(check(s.current(alone),'u0-2'),1)
  assert.equal(check(s.current(alone),mixed),0)
  assert.equal(check(s.current(alone),''),0)
  assert.equal(check(s.current(mixed),'u0-2'),0)
  assert.equal(check(sample([scope,twins]).card()),2)
  assert.equal(check(sample([scope,single,single]).card()),2)
  assert.equal(check(sample([scope,single]).card()),1)
  assert.equal(check(sample([scope + '。' + single]).card()),1)
})

test('owner review: live sources do not reuse a file pin or a duplicated unsupported claim', () => {
  const text = '禁止修改 alpha.txt'
  const s = sample([scope + '。' + single,single])
  const check = (card,...sources) => checkTaskCard(card, {
    constraints:sources.map(source => ({text,certain:true,source})),
  }).missing
  assert.equal(check(s.card(),'',''),1)
  const active = s.card([s.history('n1-1-1')],[{seq:2,text}])
  assert.equal(check(active,''),1)
  assert.equal(check(active,'p2'),1)
  assert.equal(check(active,'n0-1-2'),0)
  assert.equal(check(active,'p2','n0-1-2'),0)
  assert.equal(check(active,'p2',''),0)
  assert.equal(checkTaskCard(s.current('n1-1-1'),{constraints:[{text:'不得修改 alpha.txt',certain:true}]}).missing,0)
})

test('owner review: live sources keep mixed English requests, corrections and separate matching files', () => {
  const s = sample(['Please prepare a list. Never edit item.txt.', 'Never edit item.txt.'])
  const current = s.current('n1-1-1')
  const check = (card,text,source) => checkTaskCard(card,{constraints:[{text,source,certain:true}]}).missing
  assert.equal(check(current,'Never edit item.txt','n0-1-2'),0)
  assert.equal(check(current,'Never edit item.txt','n1-1-1'),1)
  assert.equal(check(current,'Never edit itemtxt','n0-1-2'),1)
  const changed = sample([scope,single,'纠正 u1-1：禁止修改 replacement.txt']).card()
  assert.equal(check(changed,'禁止修改 replacement.txt','u2-1'),0)
  assert.equal(check(changed,'禁止修改 alpha.txt','u1-1'),1)
  assert.equal(check(sample([scope,twins]).card(),twins),0)
})
test('owner review: visible sources retain every live id once in a single matching draft rule', () => {
  const s = sample([scope + '。' + single + '\n' + single, single])
  const a = 'n0-1-2', b = 'n0-2-1', c = 'n1-1-1'
  for (const retired of [[],[a],[b],[c],[a,b],[a,b,c]]) {
    const card = s.card(retired.map(s.history), [{ seq:2, text:'禁止修改 alpha.txt' }])
    const old = structuredClone(card)
    const draft = cards.handoffCardSections(card)
    assert.equal(draft.constraints.length,1)
    assert.equal(draft.constraints[0].match(/alpha\.txt/gu).length,1)
    const ids = [...draft.constraints[0].matchAll(/\[([nup][\d-]+)\]/gu)].map(m => m[1])
    assert.deepEqual(ids.sort(), ['p2',a,b,c].filter(id => !retired.includes(id)).sort())
    assert.match(draft.objective,/核对文件范围/u)
    assert.doesNotMatch(draft.objective,/alpha\.txt/u)
    assert.deepEqual(card,old)
  }
})

test('owner review: visible sources consolidate only proven whole-line aliases', () => {
  const grouped = sample([scope,single + single,'禁止修改 alpha.txt']).card()
  const { constraints } = cards.handoffCardSections(grouped)
  assert.equal(constraints.length,1)
  assert.equal(constraints[0].match(/alpha\.txt/gu).length,1)
  for (const id of ['n1-1-1','n1-1-2','n2-1-1']) assert.ok(constraints[0].includes('[' + id + ']'))
  const extra = sample([scope + '。补充材料。' + single, '禁止修改 beta.txt。保留未分类的尾句。']).card()
  const draft = cards.handoffCardSections(extra)
  assert.match(draft.objective,/补充材料/u)
  assert.match(draft.constraints.join('\n'),/保留未分类的尾句/u)
})

test('owner review: visible sources preserve raw alias evidence and the in-flight call revision', () => {
  const card = sample([scope + '。' + single + '\n' + single]).card()
  const rows = fileRules(card)
  assert.deepEqual(rows.map(r => r.id), ['u0-2','n0-1-2','n0-2-1'])
  const ledger = makeBehaviorLedger(), task = {}, available = new Set(['u0-2'])
  const exec = { name:'edit', callId:'current', arguments:{file_path:'alpha.txt'} }
  assert.equal(ledger.observe(task, 'same', rows, available, exec),true)
  const panel = () => ledger.describe(task, 'same', fileRules(card))
  assert.match(panel(),/可核文件规则 2 · 来源 \[n0-1-2\]、\[n0-2-1\]；动作意图 conflict.*unknown.*available-but-conflicting-attempt/u)
  ledger.observe(task, 'same', fileRules(card), available, exec, {isError:true})
  assert.match(panel(),/conflict.*failed.*available-but-conflicting-attempt/u)
  assert.doesNotMatch(ledger.describe(task, 'other', rows),/failed|available-but-conflicting-attempt/u)
})

test('owner review: visible sources keep a separate pin, correction and mismatched original line', () => {
  const s = sample([scope,single,'纠正 u1-1：禁止修改 replacement.txt'])
  const active = s.card([], [{seq:3,text:'禁止修改 replacement.txt'}])
  const draft = cards.handoffCardSections(active)
  assert.doesNotMatch(JSON.stringify(draft), /alpha\.txt/u)
  const text = draft.constraints.join('\n')
  assert.match(text,/\[p3\]/)
  assert.match(text,/\[u2-1\]/)
  const ledger = makeBehaviorLedger()
  const rows = fileRules(active)
  assert.match(ledger.describe({}, 'c', rows),/可核文件规则 2 · 来源 \[p3\]、\[u2-1\]/u)
  const other = {id:'n2-1-1', op:'ban', name:'other.txt', version:1}
  assert.match(ledger.describe({}, 'c', [...rows,other]),/可核文件规则 3/u)
})

const conflict = (card, file) => makeBehaviorLedger().observe({}, 'c', fileRules(card), new Set(), {
  callId: 'planned', name:'write', arguments:{ file_path:file },
})

test('owner review: one source at a time, same text elsewhere and both pins survive', () => {
  const s = sample([scope,twins,single,'禁止修改 gamma.txt。'])
  const pins = [{seq:4,text:'禁止修改 notes.txt'}, {seq:6,text:'禁止修改 archive.txt'}]
  const old = structuredClone(s.events)
  const first = s.card([s.history('n1-1-1')],pins)
  assert.ok(!sources(first,'alpha.txt').includes('n1-1-1'))
  assert.ok(sources(first,'alpha.txt').includes('n2-1-1'))
  assert.equal(conflict(first,'alpha.txt'),true)
  const final = s.card(['n1-1-1','n2-1-1'].map(s.history),pins)
  assert.deepEqual(sources(final,'alpha.txt'),[])
  assert.equal(conflict(final,'alpha.txt'),false)
  for (const file of ['beta.txt','gamma.txt','notes.txt','archive.txt']) assert.equal(conflict(final,file),true)
  assert.deepEqual(sources(final,'beta.txt'),['n1-1-2'])
  assert.deepEqual(sources(final,'notes.txt'),['p4'])
  assert.deepEqual(sources(final,'archive.txt'),['p6'])
  const sections = cards.handoffCardSections(final)
  assert.doesNotMatch(JSON.stringify(sections)+s.recovery(final),/alpha\.txt/)
  assert.match(sections.constraints.join(' '),/n1-1-2.*beta\.txt/)
  assert.match(s.recovery(final),/n1-1-2.*beta\.txt/)
  assert.deepEqual(s.events,old)
})

for (const [line,first,second] of [
  ['目标：整理清单。禁止修改 alpha.txt。禁止修改 beta.txt。','n0-1-2','n0-1-3'],
  ['请整理清单。禁止修改 alpha.txt。禁止修改 beta.txt。','n0-1-2','n0-1-3'],
  ['Please prepare a list. Do not edit alpha.txt. Never edit beta.txt.','n0-1-2','n0-1-3'],
  ['New task: prepare a list. Do not edit alpha.txt. Do not edit beta.txt.','n0-1-2','n0-1-3'],
  ['目标：整理清单\n禁止修改 alpha.txt。\n不要修改 beta.txt。','n0-2-1','n0-3-1'],
]) test('owner review: all active views retain exactly the sibling and goal in ' + line, () => {
  const s = sample([line])
  const card = s.current(first)
  const sections = cards.handoffCardSections(card)
  const active = [sections,s.recovery(card),card.items,card.candidateGoal,dshRows(card.facts,s.session.id)]
  assert.doesNotMatch(JSON.stringify(active),/alpha\.txt/)
  assert.match(sections.objective,/清单|list/)
  assert.deepEqual(sources(card,'beta.txt'),[second])
  assert.equal(checkTaskCard(card,{constraints:[],nextStep:'edit beta.txt'}).nextEdit,'beta.txt')
  assert.equal(checkTaskCard(card,{constraints:[],nextStep:'edit alpha.txt'}).nextEdit,undefined)
  assert.ok(checkTaskCard(card,{constraints:[]}).missing>=1)
  assert.equal(conflict(card,'alpha.txt'),false)
  assert.equal(conflict(card,'beta.txt'),true)
  const state = initialGuardState(s.session.header)
  const panel = renderPanel(s.session,state,card,'test',null,s.task,null)
  assert.doesNotMatch(panel,/alpha\.txt/)
  assert.ok(panel.includes(first) && panel.includes('已撤回') && panel.includes(second))
  assert.match(cards.lookupSession(s.session,card,'read',first).text,/已撤回.*alpha\.txt/)
  assert.match(cards.lookupSession(s.session,card,'find','alpha.txt').text,/已撤回.*alpha\.txt/)
  assert.match(cards.lookupSession(s.session,card,'read','m0').text,/原话记录.*alpha\.txt/s)
  const other = s.current(second)
  assert.equal(conflict(other,'alpha.txt'),true)
  assert.equal(conflict(other,'beta.txt'),false)
})

for (const corrections of [['纠正 u0-1：新版清单'], ['纠正 u0-1：新版清单', '纠正 u1-1：终版清单']]) {
  test('owner review: a corrected goal preserves sibling withdrawals after ' + corrections.length + ' edits', () => {
    const line = scope + '。' + twins
    const s = sample([line, ...corrections])
    const card = s.current('n0-1-2')
    const sections = cards.handoffCardSections(card)
    assert.match(sections.objective, /新版清单|终版清单/u)
    assert.deepEqual(card.withdrawn?.map(row => row.id), ['n0-1-2'])
    assert.equal(conflict(card, 'alpha.txt'), false)
    assert.equal(conflict(card, 'beta.txt'), true)
    assert.ok(cards.fileClause(s.session, card, 'n0-1-3'))
    assert.doesNotMatch(JSON.stringify([sections, s.recovery(card)]), /alpha\.txt/u)
    assert.match(sections.constraints.join(' '), /beta\.txt/u)
    const repeated = sample([line, ...corrections, single])
    assert.equal(conflict(repeated.current('n0-1-2'), 'alpha.txt'), true)
  })
}

test('owner review: projections ignore mismatched event identity, wrong version, aliases and a corrected source', () => {
  const s = sample([scope,single])
  const base=s.history('n1-1-1')
  assert.equal(conflict(s.card([base]),'alpha.txt'),false)
  for (const changed of [{version:2},{event:structuredClone(base.event)},{id:'u1-1'},{id:'p1'},{id:'n1-1-2'}]) {
    assert.equal(conflict(s.card([{...base,...changed}]),'alpha.txt'),true)
  }
  const edited = sample([scope,single,'纠正 u1-1：禁止修改 replacement.txt'])
  assert.equal(conflict(edited.current('n1-1-1'),'replacement.txt'),true)
})

test('owner review: original punctuation and precise source are available, ambiguous inputs stay intact', () => {
  const s = sample([scope,twins])
  assert.equal(typeof cards.fileClause,'function')
  assert.equal(cards.fileClause(s.session,s.card(),'n1-1-1').original,single)
  assert.equal(cards.fileClause(s.session,s.card(),'n1-1-2').original,'禁止修改 beta.txt。')
  for (const input of ['禁止修改 *.tmp。','禁止修改 alpha.txt，除非完成检查。','禁止修改 alpha.txt。除非获得许可。',
    '文档写着“禁止修改 alpha.txt。”','禁止修改 alpha.txt。其余情况需另行决定。',
    'Do not edit alpha.txt. Unless the owner approves.','Do not edit alpha.txt?','禁止修改 alpha.txt。密码：示例',
    '禁止修改 alpha.txt。禁止修改 beta.txt。\u202e','禁止修改 alpha.txt。禁止修改 beta.txt。\u200b']) {
    const trial=sample([scope,input])
    assert.equal(cards.fileClause(trial.session,trial.card(),'n1-1-1'),null,input)
  }
  for(const wrong of [{kind:'tool'},{kind:'model'},{kind:'user',principal:{kind:'guest'}}]) {
    s.events[1].data.source=wrong
    assert.equal(cards.fileClause(s.session,s.card(),'n1-1-1'),null)
  }
})

test('owner review: negative withdrawal clauses preserve exact selectable sources', async t => {
  const goal = '目标：整理通知'
  const only = '只修改 display.txt。'
  const ban = '禁止修改 register.txt。'
  const cases = [
    ['direct', '', ban, ''],
    ...['没有被','没有','未被','未'].flatMap(form =>
      ['撤回','撤销','取消','解除'].map(action => [form + action, '这条限制' + form + action + '。', ban, ''])),
    ['ASCII stop', '这条限制没有被撤销. ', 'Never edit register.txt.', ''],
    ['ASCII exclamation', '这条限制未被撤回! ', ban, ''],
    ['ASCII semicolon', '这条限制没有被撤销; ', ban, ''],
    ['Chinese exclamation', '这条限制没有被撤回！', ban, ''],
    ['Chinese semicolon', '这条限制未被撤销；', ban, ''],
    ['separate lines', '\n这条限制没有被撤销。\n', ban, ''],
    ['two denials', '这条限制没有解除。', ban, '这条限制未被取消。'],
    ['denial and deferral', '这条限制未被解除。', ban, '待审核后再发摘要。'],
  ]
  for (const [label, note, neighborText, tail] of cases) await t.test(label, () => {
    const input = only + note + neighborText + tail
    assert.equal(cards.captureTaskBoundary(input, true).kind, 'same')
    const s = sample([goal, input])
    const card = s.card()
    const other = note.startsWith('\n') ? 'n1-3-1' : note ? 'n1-1-3' : 'n1-1-2'
    assert.equal(conflict(card, 'display.txt'), false)
    assert.equal(conflict(card, 'scratch.txt'), true)
    assert.equal(conflict(card, 'register.txt'), true)
    const choices = card.facts.flatMap(row => {
      const item = cards.fileClause(s.session, card, row.id)
      return item ? [[row.id, item.original]] : []
    })
    assert.deepEqual(choices, [['n1-1-1',only], [other,neighborText]])
    for (const [id, original, neighbor] of [['n1-1-1',only,other], [other,neighborText,'n1-1-1']]) {
      const item = cards.fileClause(s.session, card, id)
      assert.equal(item.event, s.events[1])
      assert.equal(item.original, original)
      assert.equal(item.fact.version, 1)
      // Preview reads a separate projection. The event and live card stay unchanged.
      const projected = s.current(id)
      assert.deepEqual(projected.withdrawn.map(row => row.id), [id])
      assert.deepEqual(projected.facts, card.facts.filter(row => row.id !== id))
      assert.ok(cards.fileClause(s.session, projected, neighbor))
      const missingOrigin = {...s.session, eventAt: seq => seq === 1 ? undefined : s.session.eventAt(seq)}
      assert.equal(cards.fileClause(missingOrigin, card, id), null)
    }
    assert.deepEqual(s.card(), card)
  })
})

test('owner review: negative withdrawal clauses keep qualified sources unavailable', () => {
  const goal = '目标：整理通知'
  const only = '只修改 display.txt。'
  const ban = '禁止修改 register.txt。'
  for (const note of ['这条限制没有被撤回，仅在审核期间生效。', '这条限制已被撤回。',
                      '“这条限制没有被撤回。”', '这条限制没有被撤回。未说明哪一条。',
                      '这条限制未被撤回；仅在审核期间生效。', '这条限制没有被撤销；但我没确认。',
                      '这条限制不会被撤回。', '这条限制不要被撤回。',
                      '这条限制已被解除。', '这条限制取消了。', '解除这条限制。',
                      '这条限制不再被解除。', '这条限制可能未被解除。', '这条限制没有不被解除。',
                      '这条限制未被解除，仅在审核期间生效。', '“这条限制未被解除。”']) {
    const s = sample([goal, only + note + ban])
    const card = s.card()
    assert.equal(cards.fileClause(s.session, card, 'n1-1-1'), null, note)
    if (note.includes('，仅在') || note === '这条限制已被解除。') {
      assert.equal(conflict(card, 'scratch.txt'), false)
      assert.equal(conflict(card, 'register.txt'), true)
    }
  }
})

const probe = {kind:PROBE_SOURCE,guardCompactionSeq:0,guardCompactionId:'comp'}
const machine = { ...probe, form:'notice', [REPORT_FIELD]:JSON.stringify({ verdict:'green' }) }
const message = (source, text) => ({role:'user',id:'row',source,content:[{type:'text',text}]})
const prompt = message(probe,PROBE_MARKER+'manual]]')
const notice = message(machine,'old notice')
const invalidate = seq => ({target:'next-step',index:0,removedCount:0,inserted:[
  message({kind:PROBE_SOURCE,form:'notice',guardRecheck:{session:'sample',seq}},'此前检查已失效，请重新核对。'),
]})
const answer = {message:{content:[{type:'text',text:'DSH_GUARD_JSON: {"verdict":"green"}'}]}}

for (const kind of ['queued','answering','reported','manual','late notice','old inbox']) {
  test('owner review: a recheck notice retires ' + kind + ' in the same compaction and on replay', () => {
    const log=[]
    const add=(type,data)=>log.push({type,data,seq:log.length,time:1000+log.length})
    const replay=()=>log.reduce(applyGuardEvent,initialGuardState({id:'sample'}))
    add('compaction/end',{compactionId:'comp'})
    if (kind==='answering') add('user/message',prompt)
    if (kind==='reported') add('user/message',notice)
    if (kind==='manual') {
      add('command/run',{name:'guard',commandId:'old',args:'green'})
      add('command/done',{commandId:'old',kind:'success'})
    }
    const before=replay()
    add('agent/inbox/spliced',invalidate(log.length))
    if(kind==='queued') add('user/message',prompt)
    if(kind==='queued'||kind==='answering') {
      add('assistant/message',answer)
      add('turn/end',{turn:1})
    }
    if(kind==='old inbox') add('agent/inbox/spliced',{target:'next-step',inserted:[
      message({...machine,guardInbox:{session:'sample',id:'row',seq:log.length}},'late'),
    ]})
    if(kind==='late notice') add('user/message',notice)
    const state = replay()
    assert.equal(state.report,null)
    assert.equal(state.firstAudit,null)
    assert.equal(buildView(state).effective,null)
    assert.equal(state.auditRevision,before.auditRevision+1)
    assert.equal(state.lastCompaction.seq,0)
    assert.equal(state.reviewSeq,log.find(e=>e.type==='agent/inbox/spliced').seq)
    assert.equal(state.withdrawn,undefined)
    assert.deepEqual(replay(),state)
    const fresh = applyGuardEvent(state,{type:'user/message',seq:log.length,
      data:message({...machine,guardReviewSeq:state.reviewSeq},'current')})
    assert.equal(fresh.report?.seq,log.length)
  })
}
