import { handoffLabel } from '../lib/core.js'
import assert from 'node:assert/strict'
import test from 'node:test'

async function loadClient(t) {
  const storage = new Map()
  const previous = globalThis.window
  t.after(() => { globalThis.window = previous })
  const hooks = []
  let cursor = 0
  let loaded = null
  globalThis.window = {
    localStorage: {
      getItem: (key) => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, value),
    },
    __ModuleLoader__: {
      load(definition) {
        loaded = definition
      },
    },
  }
  const React = {
    createElement: (...args) => ({ type: 'element', args }),
    useRef(initial) {
      return React.useState(() => ({current:initial}))[0]
    },
    useEffect(start) {
      const [stop] = React.useState(start)
      if (typeof stop === 'function') t.after(stop)
    },
    useState(initial) {
      const index = cursor++
      if (!(index in hooks)) hooks[index] = typeof initial === 'function' ? initial() : initial
      return [hooks[index], (next) => {
        hooks[index] = typeof next === 'function' ? next(hooks[index]) : next
      }]
    },
  }
  await import('../lib/client.js?' + encodeURIComponent(t.name))
  assert.ok(loaded !== null)
  assert.equal(loaded.id, '@local/dsh-context-guard')
  const exports = loaded.factory((name) => {
    if (name === 'react') return React
    throw new Error(`unexpected require: ${name}`)
  })
  function render(sessionId, effective, report = null, dockEpoch = 0, handoff = null) {
    cursor = 0
    const view = { compactions: 0, lastCompaction: null, probe: { status: 'answered' }, effective, report, dockEpoch }
    const tree = exports.ContextGuardDock({ sessionId, useProjection: () => ({ ...view, handoff }) })
    const elements = []
    function visit(node) {
      if (!node?.args) return
      elements.push(node.args)
      node.args.slice(2).forEach(visit)
    }
    visit(tree)
    const button = (name) => elements.find(([tag, , label]) => tag === 'button' && label === name)?.[1]
    const has = (className) => elements.some(([, attrs]) => attrs?.className === className)
    const textOf = (name) => elements.find(([, attrs]) => attrs?.className === name)?.[2]
    return { button, has, done: textOf('dcg_offer_done'), offer: textOf('dcg_offer_meta') }
  }
  return { exports, render, remount: () => { hooks.length = 0 }, begin: () => { cursor = 0 } }
}

test('owner review: the current dock requests a preview first, a main-view switch invalidates it', async t => {
  const {exports,begin,remount}=await loadClient(t)
  const requests=[], subscriptions=new Set()
  let generation={id:1},mainView=1,slot
  const source = read => ({getSnapshot:read,subscribe(fn){ subscriptions.add(fn);return ()=>subscriptions.delete(fn) }})
  const services={
    sessions:{ retainInfo:()=>source(()=>({retainedBy:{mainView}})) },
    connection:{ isLoopback:true,interactions:'answer',generation:source(()=>generation),state:source(()=>'connected'),
      rpc:{async call(channel,method,{args},signal) {
        requests.push({channel,method,args,signal})
        if(args.event)return {ok:true,value:{state:'refused'}}
        return {ok:true,value:args.clause ? {state:'preview',view:'synthetic-view',display:'正待本机核对'} :
          {state:'choices',choices:[{id:'n1-1-1',text:'禁止修改 alpha.txt'}]}}
      }} },
  }
  exports.apply({slots:{inject:(_,fn)=>fn(),register(def){slot=def}},get:key=>services[key]})
  const props={...slot.inject('A'),useProjection:()=>({windowsReview:true,compactions:0,lastCompaction:null,
    probe:{status:'none'},effective:null,report:null,files:[],pins:[]})}
  const find=(node,match)=>{
    if (node?.args && match(...node.args)) return node.args
    const children=Array.isArray(node) ? node : node?.args?.slice(2) ?? []
    for (const child of children) { const row=find(child,match); if(row)return row }
  }
  const button=(node,label)=>find(node,(tag,_,name)=>tag==='button'&&name===label)?.[1]
  const component=name=>tag=>typeof tag==='function' && tag.name===name
  const dock=()=>{begin();return exports.ContextGuardDock(props)}
  button(dock(),'详情').onClick()
  const [Details,detailProps]=find(dock(),component('Details'))
  const [Review,reviewProps]=find(Details(detailProps),component('ReviewControl'))
  remount()
  const render=()=>{begin();return Review(reviewProps)}
  assert.equal(button(render(),'请求本机核验'),undefined)
  assert.equal(requests.length,0)
  await button(render(),'撤回限制').onClick()
  await button(render(),'核对 n1-1-1').onClick()
  assert.deepEqual(requests.map(r=>[r.channel,r.method,r.args.clause]),[
    ['/api','contextGuardReview/preview',''],['/api','contextGuardReview/preview','n1-1-1'],
  ])
  await button(render(),'请求本机核验').onClick()
  assert.deepEqual(requests.at(-1).args,{event:{sessionId:'A',view:'synthetic-view',operation:'requestLocalReview'}})
  assert.equal(button(render(),'请求本机核验'),undefined)
  await button(render(),'撤回限制').onClick()
  await button(render(),'核对 n1-1-1').onClick()
  const stale=button(render(),'请求本机核验')
  mainView=0
  for(const listener of subscriptions)listener()
  generation={id:2}
  mainView=1
  assert.equal(requests.at(-1).signal.aborted,true)
  await stale.onClick()
  assert.equal(requests.length,5)
  assert.equal(button(render(),'请求本机核验'),undefined)
})

test('client bundle loads and registers the context-guard dock', async (t) => {
  const { exports } = await loadClient(t)
  assert.equal(typeof exports.apply, 'function')
  assert.deepEqual(exports.inject, ['slots'])
  assert.equal(typeof exports.ContextGuardDock, 'function')

  const registrations = []
  const injected = []
  const ctx = {
    slots: {
      inject(name, callback) {
        injected.push(name)
        callback()
      },
      register(definition, component) {
        registrations.push({ definition, component })
        return () => {}
      },
    },
  }
  exports.apply(ctx)
  assert.deepEqual(injected, ['conversation.input.dock'])
  assert.equal(registrations.length, 1)
  assert.equal(registrations[0].definition.id, 'context-guard')
  assert.equal(registrations[0].definition.order, 20)
  assert.equal(registrations[0].component, exports.ContextGuardDock)

  const view = {
    compactions: 1,
    probe: { status: 'due' },
    effective: null,
    report: null,
    files: [],
    pins: [],
    headline: '⏳ 自检待运行',
    advice: '先运行 /guard check',
    lastCompaction: { failed: false, shadowedTokens: 9000 },
    request: { model: 'deepseek-flash' },
  }
  const tree = registrations[0].component({ useProjection: () => view })
  assert.equal(tree.type, 'element')
  assert.equal(tree.args[1]['data-context-guard'], true)
})

const red = { level: 'red', at: 42, seq: 12, source: 'user' }
const ack = (decision) => ({ ok: true, json: async () => ({ ok: true, decision }) })

test('only show verification for the requested handoff', async (t) => {
  const { render } = await loadClient(t)
  t.mock.method(globalThis, 'fetch', async () => ({ ok: true, json: async () => ({ ok: true, decision: 'yes', requestId: 'R' }) }))
  const prompt = render('A', red)
  assert.match(prompt.offer, /云端.*计费.*较早.*可能.*范围/u)
  await prompt.button('写交接单').onClick()
  const status = (id, status, detail = 'tail') =>
    render('A', red, null, 0, { id, status, label: handoffLabel({ status, detail }) }).done
  assert.match(status('R', 'repaired', 'pins'), /补回固定禁令/)
  assert.match(status('R', 'pending', 'conflict'), /歧义或冲突/)
  assert.match(status('old', 'verified'), /尚无核验回执/)
  assert.match(status('old', 'verified'), /另一.*请求.*\/guard status.*只显示最近.*别.*本次/)
  assert.doesNotMatch(status('old', 'verified'), /交接单已读回|重新请求/)
  assert.match(render('A', red).done, /等本轮结束后.*\/guard status/)
  assert.match(render('A', red, null, 0, { id: 'R', status: 'requested', label: '等写入结束再核对本次文件' }).done, /等写入结束/)
  assert.match(status('R', 'pending'), /待核验/)
  assert.match(status('R', 'repaired'), /自动修复尾行/)
  assert.match(status('R', 'verified'), /结构与固定约束/)
  assert.match(status('R', 'verified', 'reviewed'), /文稿.*不授予执行权限/)
  assert.match(status('R', 'repaired', 'restored'), /不授予执行权限/)
  assert.match(status('R', 'pending', 'unsupported'), /授权或完成.*不授予执行权限/)
})

test('later dismisses only one verdict, including after a remount', async (t) => {
  const { render, remount } = await loadClient(t)
  const send = t.mock.method(globalThis, 'fetch', async () => ack('no'))
  await render('A', red).button('稍后').onClick()
  assert.equal(render('A', red).has('dcg_offer'), false)
  assert.ok(render('A', { ...red, level: 'yellow' }).has('dcg_bar'))
  const next = { ...red, seq: 13 }
  assert.ok(render('A', next).has('dcg_offer'))
  remount()
  assert.equal(render('A', red).has('dcg_offer'), false)
  assert.ok(render('A', next).has('dcg_offer'))
  assert.ok(render('B', red).has('dcg_offer'))
  const report = { at: 42 }
  const audit = { ...red, source: 'report' }
  assert.ok(render('A', audit, report).has('dcg_offer'))
  assert.equal(send.mock.callCount(), 1)
  assert.deepEqual(JSON.parse(send.mock.calls[0].arguments[1].body), { sessionId: 'A', decision: 'no' })
})

test('a dismissed report does not suppress a later user verdict or the next report', async (t) => {
  const { render, remount } = await loadClient(t)
  t.mock.method(globalThis, 'fetch', async () => ack('no'))
  const report = { at: 42 }
  const audit = { ...red, source: 'report' }
  await render('A', audit, report).button('稍后').onClick()
  remount()
  assert.equal(render('A', audit, report).has('dcg_offer'), false)
  assert.ok(render('A', { ...red, seq: 13 }, report).has('dcg_offer'))
  assert.ok(render('A', { ...audit, seq: 14 }, report).has('dcg_offer'))
})

test('a successful request belongs only to the active red verdict', async (t) => {
  const { render } = await loadClient(t)
  t.mock.method(globalThis, 'fetch', async () => ack('yes'))
  await render('A', red).button('写交接单').onClick()
  assert.ok(render('A', red).has('dcg_offer_done'))
  assert.equal(render('A', { ...red, level: 'green' }).has('dcg_offer_done'), false)
  assert.ok(render('A', { ...red, at: 44 }).has('dcg_offer'))
})

test('hiding a dock survives remount only for that session and never hides a red prompt', async (t) => {
  const { render, remount } = await loadClient(t)
  render('A', red).button('×').onClick()
  remount()
  assert.equal(render('A', red).has('dcg_bar'), false)
  assert.ok(render('A', red).has('dcg_offer'))
  remount()
  assert.ok(render('B', red).has('dcg_bar'))
  remount()
  assert.ok(render('A', red, null, 1).has('dcg_bar'))
})

test('a wrong acknowledgement cannot report success or dismiss a red verdict', async (t) => {
  const { render } = await loadClient(t)
  t.mock.method(globalThis, 'fetch', async () => ack('no'))
  await render('A', red).button('写交接单').onClick()
  assert.equal(render('A', red).has('dcg_offer_done'), false)
  assert.ok(render('A', red).button('写交接单'))
})

test('late replies cannot overwrite an in-flight decision on a new report', async (t) => {
  const { render } = await loadClient(t)
  const resolvers = []
  t.mock.method(globalThis, 'fetch', () => new Promise((resolve) => resolvers.push(resolve)))
  const first = render('A', red).button('写交接单').onClick()
  const next = { ...red, source: 'report', seq: 14 }
  const second = render('A', next).button('稍后').onClick()
  resolvers[0](ack('yes'))
  await first
  assert.equal(render('A', next).button('稍后').disabled, true)
  resolvers[1](ack('no'))
  await second
  assert.equal(render('A', next).has('dcg_offer'), false)
})
