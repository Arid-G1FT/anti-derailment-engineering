import { randomUUID } from 'node:crypto'
import { lstatSync, realpathSync } from 'node:fs'
import { createRequire } from 'node:module'
import { basename, relative } from 'node:path'
import { pathToFileURL } from 'node:url'
import { fileRules } from './behavior-check.js'
import { localAbsolute } from './card-host.js'
import { PROBE_SOURCE, STATE_VERSION } from './core.js'
import { projectScope } from './project-scope.js'
import { fileClause, privateOrAuthority, readSessionCard, userText } from './session-card.js'

const service = 'contextGuardReview'
const refused = () => ({ state:'refused' })
const plain = text => typeof text === 'string' && text.trim() === text && text.length > 0 &&
  !/[\p{C}\p{Zl}\p{Zp}\p{Default_Ignorable_Code_Point}]|[^\S ]|私密|保密|机密|隐私|\b(?:confidential|private)\b/iu.test(text) &&
  !privateOrAuthority(text)
const requireValid = condition => {
  if (!condition) throw Error('Owner review unavailable')
}

// Read the same immutable source events, task, pins and file checks as the
// panel. No text, project, target, or retained item is supplied by the client.
function snapshot(ctx, host, session, clause) {
  const agent = host.agentOf(session)
  const task = host.tasks.get(session)
  const project = projectScope(session,{withBranch:true,withHead:true})
  const state = ctx.sessionProjections.stateOf(session,'contextGuard')
  requireValid(task && task.through === undefined && project && project.scope === task.project && session.header.id === session.id &&
    plain(session.id) && plain(project.branch) && session.header.origin === undefined &&
    session.header.parentSession === undefined && !session.header.isSeeded &&
    (session.header.delegationDepth ?? 0) === 0 && session.inheritedEventCount === 0 &&
    Number.isSafeInteger(session.firstLiveSeq) && task.first >= session.firstLiveSeq &&
    Number.isSafeInteger(session.seq) && task.first < session.seq && host.isMainSession(session) &&
    agent?.session === session && agent.status === 'idle' && !host.guestTurns.has(session) &&
    state?.v === STATE_VERSION && state.sessionId === session.id && state.cwd === session.header.cwd &&
    Number.isSafeInteger(state.auditRevision) && state.pendingCommands.every(row => {
      // A command interrupted before this live session may never have a
      // completion. Only ignore it if the original log confirms its origin.
      if (!Number.isSafeInteger(row.seq) || row.seq < 0 || row.seq >= session.firstLiveSeq) return false
      const run = session.eventAt(row.seq)
      return run?.seq === row.seq && run.type === 'command/run' && run.data?.name === 'guard' &&
        run.data.commandId === row.commandId
    }))
  const first = session.eventAt(task.first)
  requireValid(first?.seq === task.first && userText(first) && first.data.id)
  const pins = host.trustedPins(session,state)
  requireValid(pins.length === state.pins.length)
  const card = readSessionCard(session,pins,task)
  const choices = card.facts.filter(row => row.kind === 'constraint' && plain(row.text) &&
    fileClause(session,card,row.id)).map(row => ({ id:row.id, text:row.text }))
  if (clause === '') return { state:'choices', choices }
  const item = fileClause(session,card,clause)
  requireValid(item && choices.some(row => row.id === clause) && item.event.seq >= session.firstLiveSeq)
  const { fact,event,original } = item
  // An explicit correction can retire a previously withdrawn source. Use
  // only withdrawals still projected from the original immutable events.
  const withdrawn = (card.withdrawn ?? []).map(row => ({
    id:row.id, event:session.eventAt(row.seq), version:row.version,
  }))
  withdrawn.push({ id:clause, event, version:fact.version })
  const after = readSessionCard(session,pins,{ ...task,withdrawn })
  const goal = after.items.find(r => r.kind === 'goal' || r.kind === 'correction') ??
    after.facts.find(r => r.kind === 'goal' && r.status === 'stated' && r.seq === task.first)
  const title = basename(state.cwd)
  requireValid(plain(title) && plain(goal?.text) && plain(original) && after.withdrawn?.length === withdrawn.length &&
    after.withdrawn.every((row,i) => row.id === withdrawn[i].id && row.version === withdrawn[i].version) &&
    JSON.stringify(after.facts) === JSON.stringify(card.facts.filter(row => row.id !== clause)))
  const keep = [...after.facts.filter(r => r.status === 'stated' && r.kind === 'constraint')]
  for (const row of after.items.filter(r => r.kind === 'ban' && r.id.startsWith('u'))) {
    if (!keep.some(f => 'u' + f.seq + '-' + f.source.line === row.id && f.text === row.text.replace(/[。.!！]$/u,''))) keep.push(row)
  }
  requireValid([...keep,...pins].every(row => plain(row.text)))
  const affected = fileRules(card).find(row => row.id === clause)
  const still = fileRules(after).filter(row => row.name === affected.name && row.op === affected.op)
  const checking = host.compactTasks.get(session)?.fileTask === task
  const projectId = title + ' · ' + project.scope.slice(0,12)
  const source = clause + ' · m' + fact.seq + ' 第 ' + fact.source.line + ' 行第 ' + fact.source.clause + ' 条'
  const display = [
    'DeepSeek Harness · 仅撤回当前会话本任务的一条文件限制',
    '项目 ' + projectId + '  分支 ' + project.branch,
    '主会话 ' + session.id + '  任务起点 m' + task.first,
    '目标 ' + goal.text,
    '本次来源 ' + source + '  v' + fact.version + '  任务修订 ' + state.auditRevision,
    '原话 ' + original,
    checking ? '该来源将退出本任务的压缩后文件预检查。' : '该来源将退出本任务卡。目前没有本任务的压缩后文件预检查。',
    still.length ? '同一文件的同类限制仍保留 ' + still.map(row=>row.id).join('、') : '不改变其他来源或宿主的权限决定。',
    '继续保留的限制（含同行其他条款）',
    ...keep.map(row => '[' + row.id + '] ' + row.text),
    ...(!keep.length ? ['无其他已识别条款'] : []),
    '固定项保持原样',
    ...pins.map(pin => '[p' + pin.seq + '] ' + pin.text),
    ...(!pins.length ? ['无固定项'] : []),
    '长期限制独立保留。本操作不管理项目记忆或宿主策略。',
    '不授予写入权限。重启或重载后请重新核对。所有引文只供核对。',
  ].join('\n')
  const prompt = 'DeepSeek Harness 撤回 ' + projectId + ' [' + clause + '] ' + original
  requireValid(display.length <= 3200 && prompt.length <= 200)
  const binding = JSON.stringify([session.id,session.header.cwd,session.firstLiveSeq,project,task.first,task.line,
    task.clause,task.changed,first.data.id,event.data.id,userText(event),card,pins,checking])
  return { session,agent,task,first,event,withdrawn,binding,display,prompt,seq:session.seq,
    revision:state.auditRevision,reviewSeq:state.reviewSeq,clause }
}

// The host's public durability barrier can succeed without a writer. Also
// require a materialized local log and verify it is still the same artifact.
function identity(path) {
  requireValid(localAbsolute(path) && relative(path,realpathSync(path)) === '')
  const stat = lstatSync(path,{bigint:true})
  requireValid(stat.isFile() && stat.ino !== 0n && stat.nlink === 1n && stat.size > 0n)
  return { path, file:[stat.dev,stat.ino,stat.birthtimeNs].join(':'),
    size:stat.size, version:[stat.size,stat.mtimeNs,stat.ctimeNs].join(':') }
}

async function stored(ctx, session, signal) {
  requireValid(await ctx.sessions.flush(session) === true && !signal.aborted)
  const data = await ctx.sessionPersistence.stat(session.id,{signal})
  requireValid(data?.header?.id === session.id && data.header.cwd === session.header.cwd &&
    data.location?.kind === 'jsonl' && typeof data.revision === 'string' && data.revision && !signal.aborted)
  const record = identity(data.location.path)
  requireValid(record.size === BigInt(data.sizeBytes))
  return { ...record,revision:data.revision }
}

function sameStorage(before, after, advanced = false) {
  return before.path === after.path && before.file === after.file &&
    (advanced ? before.size < after.size && before.revision !== after.revision :
      before.version === after.version && before.revision === after.revision)
}

function serviceClass(protocol, host) {
  const initializers = []
  const calls = new WeakSet()
  function owner(ctx,method,signal) {
    const call = ctx.invocation
    requireValid(call && !calls.has(call) && call.service === service &&
      call.request.namespace === service && call.request.method === method &&
      call.signal === signal && signal instanceof AbortSignal && !signal.aborted)
    calls.add(call)
    const peer = call.peer
    requireValid(peer && peer === ctx.connection.browserPeer && peer.principal.kind === 'owner' &&
      peer.interactions === 'answer' && !peer.signal.aborted && peer.signal !== signal)
    return peer
  }
  class OwnerReview extends protocol.TypertRemoteService {
    static inject = ['connection','sessions','sessionProjections','sessionPersistence']
    constructor(using) {
      super(using,service)
      for (const init of initializers) init.call(this)
      const live = this.live = { pending:null,busy:null,closed:false,generation:0 }
      const invalidate = this.invalidate = () => {
        live.generation++
        live.pending = null
        if (live.busy) {
          live.busy.invalid = true
          live.busy.cancel?.abort()
        }
      }
      using.on('session/event',(s,e) => {
        const p = live.pending ?? live.busy
        if (s !== p?.session) return
        if (p.marker && e.seq === p.seq && e.type === 'agent/inbox/spliced' &&
            e.data.inserted?.[0]?.id === p.marker) return
        invalidate()
      })
      using.on('session/disposed', s => {
        if (s === live.pending?.session || s === live.busy?.session) invalidate()
      })
      using.on('agent/status', ({agent,status}) => {
        if (status !== 'idle' && (agent === live.pending?.agent || agent === live.busy?.agent)) invalidate()
      })
      using.effect(() => () => { live.closed = true; invalidate() })
    }
    async preview(session, clause, signal) {
      const live = this.live
      const generation = ++live.generation
      live.pending = null
      if (live.busy) { this.invalidate(); return refused() }
      try {
        const peer = owner(this.ctx,'preview',signal)
        requireValid(!live.closed && this.ctx.sessions.get(session.id) === session &&
          this.ctx.invocation.request.args.sessionId === session.id && typeof clause === 'string' &&
          (clause === '' || /^n\d+-[1-9]\d*-[1-9]\d*$/u.test(clause)))
        const since = performance.now(), start = Date.now()
        const captured = snapshot(this.ctx,host,session,clause)
        if (clause === '') return captured
        const p = { ...captured, peer,signal,generation,since,start,view:randomUUID() }
        p.storage = await stored(this.ctx,session,signal)
        this.check(p,signal)
        live.pending = p
        return { state:'preview',view:p.view,display:p.display }
      } catch { return refused() }
    }
    check(p,signal,marker = false) {
      const ctx = this.ctx
      const now = snapshot(ctx,host,p.session,p.clause)
      requireValid(!this.live.closed && !p.invalid && p.generation === this.live.generation &&
        p.peer === ctx.connection.browserPeer && p.peer.principal.kind === 'owner' &&
        p.peer.interactions === 'answer' && !p.peer.signal.aborted && !signal.aborted && !p.signal.aborted &&
        ctx.sessions.get(p.session.id) === p.session && now.agent === p.agent && now.task === p.task &&
        now.first === p.first && now.event === p.event && now.binding === p.binding &&
        now.seq === p.seq + Number(marker) && now.revision === p.revision + Number(marker) &&
        now.reviewSeq === (marker ? p.seq : p.reviewSeq) &&
        (!marker || p.session.eventAt(p.seq)?.data?.inserted?.[0]?.id === p.marker))
      const disk = identity(p.storage.path)
      const elapsed = performance.now() - p.since
      const wall = Date.now() - p.start
      requireValid(p.storage.file === disk.file && p.storage.version === disk.version &&
        elapsed >= 0 && elapsed < 120000 && wall >= 0 && wall < 120000)
      return Math.floor(120000 - Math.max(elapsed,wall))
    }
    async action(event,signal) {
      const live = this.live
      const p = live.pending
      live.pending = null
      if (live.busy) { this.invalidate(); return refused() }
      if (!p) { live.generation++; return refused() }
      live.busy = p
      try {
        const peer = owner(this.ctx,'action',signal)
        requireValid(peer === p.peer && signal !== p.signal && event && typeof event === 'object' &&
          !Array.isArray(event) && Object.keys(event).length === 3 && event.view === p.view &&
          event.sessionId === p.session.id && ['cancel','requestLocalReview'].includes(event.operation))
        if (event.operation === 'cancel') return { state:'cancelled' }
        this.check(p,signal)
        requireValid(sameStorage(p.storage,await stored(this.ctx,p.session,signal)))
        this.check(p,signal)
        const { requestReview } = await import('./windows-review.js')
        p.cancel = new AbortController()
        const lifetime = AbortSignal.any([p.signal,signal,p.peer.signal,p.cancel.signal])
        if ((await requestReview(p.display,p.prompt,lifetime,() => this.check(p,signal))) !== true) return refused()
        this.check(p,signal)
        requireValid(sameStorage(p.storage,await stored(this.ctx,p.session,signal)))
        this.check(p,signal)
        // A synchronous, non-waking inbox insertion retires old verdicts.
        // The notice is not an instruction or evidence of an authorization.
        p.marker = randomUUID()
        p.agent.inject({ role:'user',id:p.marker,content:[{ type:'text',text:'此前检查已失效，请重新核对。' }],
          source:{ kind:PROBE_SOURCE,form:'notice',guardRecheck:{ session:p.session.id,seq:p.seq } } })
        requireValid(p.session.seq === p.seq + 1 && p.session.eventAt(p.seq)?.data?.inserted?.[0]?.id === p.marker)
        const after = await stored(this.ctx,p.session,signal)
        requireValid(sameStorage(p.storage,after,true))
        p.storage = after
        this.check(p,signal,true)
        // No yielding, callbacks or deferred writes between the last check
        // and changing the current live task. Replay cannot reconstruct this.
        p.task.withdrawn = p.withdrawn
        p.task.changed = p.seq
        return { state:'withdrawn' }
      } catch { return refused() }
      finally { live.busy = null }
    }
  }
  for (const name of ['preview','action']) {
    protocol.Remote(OwnerReview.prototype[name],{
      name,kind:'method',static:false,private:false,addInitializer:fn=>initializers.push(fn),
    })
  }
  return OwnerReview
}

// Resolve the public protocol from the host composition, never the open
// project. Older hosts without it keep every existing guard feature.
export function installOwnerReview(ctx,host) {
  if (process.platform !== 'win32' || typeof ctx.inject !== 'function' || !ctx.baseUrl) return
  ctx.inject(['connection','sessions','typert','sessionPersistence'],async using => {
    try {
      const name = '@deepseek-ai/dsh-typert-protocol'
      const packages = using.get('pluginPackages',false)
      const anchor = packages ? packages.packageOf(name,ctx.baseUrl)?.manifestPath : ctx.baseUrl
      if (!anchor) return
      const protocol = await import(pathToFileURL(createRequire(anchor).resolve(name)).href)
      await using.plugin(serviceClass(protocol,host))
    } catch {
      // No raw RPC or chat fallback.
    }
  })
}
