import { useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { AlertTriangle, Inbox, Clock, Bell, Plus } from 'lucide-react'
import { names, cash, dt, duration } from '../lib/format.js'
import { RollingNumber, SpotlightCard } from '../components/ui/patterns.jsx'
import { api, post } from '../lib/api.js'

// ── 老板首页：KPI 峰 + 待办墙分组折叠 + 批量验收 ──
export default function BossHome({ data, refresh, openRequest, showToast }) {
  const [folds, setFolds] = useState({})
  const [batchOpen, setBatchOpen] = useState(null) // 待批量验收的 requests 数组
  const toggleFold = k => setFolds(s => ({ ...s, [k]: !s[k] }))

  const dueRisks = data.tasks.filter(t => t.deadline_at && t.deadline_at <= data.server_time + 7200 && !['submitted', 'completed', 'cancelled', 'retired', 'withdrawn'].includes(t.status))
  const summaryUrgent = data.requests.filter(r => r.status === 'pending' && r.urgent).length
  const summaryPending = data.requests.filter(r => r.status === 'pending').length
  const summaryOverdue = data.business ? data.business.cases.filter(c => c.status !== 'closed' && c.deadline_at && c.deadline_at < data.server_time).length : 0
  const summaryUnread = data.notifications.filter(n => n.confirmed_at === null).length

  const pendingApps = (data.applications || []).filter(a => a.state === 'pending')
  const pendingRequests = data.requests.filter(r => r.status === 'pending')
  const waitDays = r => Math.max(0, Math.floor((data.server_time - r.created) / 86400))
  const sorted = pendingRequests.slice().sort((a, b) => {
    if (a.urgent !== b.urgent) return b.urgent - a.urgent
    const wa = waitDays(a) >= 2, wb = waitDays(b) >= 2
    if (wa !== wb) return wb - wa
    return a.created - b.created
  })
  const cards = sorted.map(r => {
    const task = data.tasks.find(t => t.id === r.task_id)
    const wd = waitDays(r)
    return { kind: r.kind, r, task, wd, quickable: r.kind === 'completion' || (r.kind === 'approval' && !r.detail?.v4_exception) }
  })
  const groupDefs = [['completion', '完成验收'], ['approval', '商品审批']]
  const urgentCards = cards.filter(c => c.kind === 'aftersale')
  const helpCards = cards.filter(c => c.kind === 'help')

  const quickDecision = async (r, decision, note) => {
    try {
      const full = await api('/ops/requests/' + r.id)
      await post('/requests/' + r.id + '/reply', { decision, note, view_token: full.view_token, reply_evidence_ids: [] }, data.me.id)
      showToast(decision === 'approve' ? '已处理：通过' : '已处理：退回')
      await refresh(true)
    } catch (e) { showToast(e.message, 'error') }
  }

  const stats = [
    { label: '紧急售后/求助', num: summaryUrgent, danger: summaryUrgent > 0, Icon: AlertTriangle, jump: summaryUrgent ? data.requests.find(r => r.status === 'pending' && r.urgent) : null },
    { label: '待处理事项', num: summaryPending, danger: false, Icon: Inbox, jump: null },
    { label: '逾期售后案件', num: summaryOverdue, danger: summaryOverdue > 0, Icon: Clock, jump: null },
    { label: '未读消息', num: summaryUnread, danger: false, Icon: Bell, jump: null }
  ]

  const kpiVariants = { hidden: { opacity: 0, y: 16 }, show: { opacity: 1, y: 0, transition: { duration: 0.4, ease: [0.16, 1, 0.3, 1] } } }

  return (
    <div>
      <div className="section-head flex justify-between items-center mb-5">
        <h2 className="text-xl font-extrabold before:content-['▍'] before:text-accent before:mr-1.5">待处理和派单</h2>
        <button className="btn-primary" onClick={() => openRequest({ dispatch: true })}><Plus className="w-4 h-4" />派发临时任务</button>
      </div>
      {/* KPI 峰 */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
        {stats.map((s, i) => (
          <motion.div key={s.label} variants={kpiVariants} initial="hidden" animate="show" transition={{ delay: i * 0.08 }}
            style={s.danger ? { borderLeft: '4px solid var(--danger)' } : null}>
            <SpotlightCard className={'kpi-card ' + (s.danger ? 'bg-gradient-to-br from-[#fff0ef]/90 to-white/90 border-danger/40' : '')}>
              <div className="flex items-start justify-between gap-2">
                <div>
                  <small className="text-xs font-bold" style={{ color: s.danger ? '#b42318' : 'var(--muted)' }}>{s.label}</small>
                  <RollingNumber value={s.num} className={"block font-extrabold tracking-tight mt-1"} />
                  {s.jump && s.num > 0 && <span className="kpi-go text-xs font-bold text-accent-ink">查看 ›</span>}
                </div>
                <span className={'w-9 h-9 rounded-xl grid place-items-center shrink-0 ' + (s.danger ? 'bg-danger-bg text-danger' : 'bg-accent-bg text-accent-ink')}>
                  <s.Icon className="w-4 h-4" />
                </span>
              </div>
            </SpotlightCard>
          </motion.div>
        ))}
      </div>
      {/* 紧急截止 */}
      {dueRisks.length > 0 && (
        <section className="panel mb-5">
          <h3 className="font-bold mb-3">临时任务临近截止 · {dueRisks.length}</h3>
          {dueRisks.map(t => (
            <div key={t.id} className="setting-row py-2.5 border-b border-line last:border-0">{t.title} · 截止 {dt(t.deadline_at)}</div>
          ))}
        </section>
      )}
      {/* 待审批员工申请 */}
      {pendingApps.length > 0 && (
        <section className="panel mb-5">
          <h3 className="font-bold mb-3">待审批员工申请 · {pendingApps.length}</h3>
          {pendingApps.map(item => (
            <div key={item.id} className="setting-row py-2.5">{item.category}：{item.description}</div>
          ))}
        </section>
      )}
      {/* 员工提交与求助：分组挂载（urgent/help 展开，completion/approval >3 折叠） */}
      <div className="section-head flex justify-between items-center mb-4"><h2 className="text-xl font-extrabold before:content-['▍'] before:text-accent before:mr-1.5">员工提交与求助</h2></div>
      {!pendingRequests.length && !pendingApps.length && !dueRisks.length && (
        <div className="empty py-10 text-center border border-dashed border-line-strong rounded-2xl text-muted">当前没有待处理事项。员工提交或求助后会出现在这里，也可以主动派发任务。</div>
      )}
      <div className="grid grid-cols-1 md:grid-cols-3 gap-4">
        {urgentCards.map(c => <RequestCard key={c.r.id} c={c} data={data} openRequest={openRequest} quickDecision={quickDecision} />)}
        {helpCards.map(c => <RequestCard key={c.r.id} c={c} data={data} openRequest={openRequest} quickDecision={quickDecision} />)}
        {groupDefs.map(([kind, label]) => {
          const groupCards = cards.filter(c => c.kind === kind)
          if (groupCards.length <= 3) return groupCards.map(c => <RequestCard key={c.r.id} c={c} data={data} openRequest={openRequest} quickDecision={quickDecision} />)
          const oldest = Math.max(...groupCards.map(c => waitDays(c.r)))
          const open = !!folds[kind]
          return (
            <div key={kind} className="request-fold md:col-span-3">
              <div className="flex items-center gap-2">
                <button onClick={() => toggleFold(kind)} className="flex-1 flex items-center gap-2 min-h-[44px] font-bold text-ink-2 bg-surface-2 border border-line rounded-xl px-4 hover:text-ink">
                  <span className="text-accent">{open ? '▾' : '▸'}</span>
                  {label} · {groupCards.length} 条 · 最早已等待 {oldest} 天
                </button>
                {kind === 'completion' && groupCards.length > 1 && (
                  <button className="btn-primary text-sm whitespace-nowrap" onClick={() => setBatchOpen(groupCards.map(c => c.r))}>✓ 全部验收通过</button>
                )}
              </div>
              <AnimatePresence>
                {open && (
                  <motion.div initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.2, ease: 'easeOut' }} className="grid grid-cols-1 md:grid-cols-3 gap-4 mt-4">
                    {groupCards.map(c => <RequestCard key={c.r.id} c={c} data={data} openRequest={openRequest} quickDecision={quickDecision} />)}
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          )
        })}
      </div>
      {/* 店主计划任务折叠 */}
      <PlanFold data={data} refresh={refresh} showToast={showToast} />
      {/* 批量验收弹窗 */}
      <AnimatePresence>
        {batchOpen && <BatchApproveModal requests={batchOpen} data={data} onClose={() => setBatchOpen(null)} refresh={refresh} showToast={showToast} />}
      </AnimatePresence>
    </div>
  )
}

// ── 批量验收：完成验收类全部通过（5 并发分批），紧急售后与审批类不在其中 ──
export function BatchApproveModal({ requests, data, onClose, refresh, showToast }) {
  const [busy, setBusy] = useState(false)
  const run = async () => {
    if (busy) return
    setBusy(true)
    try {
      let ok = 0
      for (let i = 0; i < requests.length; i += 5) {
        const batch = requests.slice(i, i + 5)
        const results = await Promise.allSettled(batch.map(async r => {
          const full = await api('/ops/requests/' + r.id)
          return post('/requests/' + r.id + '/reply', { decision: 'approve', note: '批量验收·老板快捷操作', view_token: full.view_token, reply_evidence_ids: [] }, data.me.id)
        }))
        ok += results.filter(x => x.status === 'fulfilled').length
        if (results.some(x => x.status === 'rejected')) throw new Error('部分失败（已完成 ' + ok + '/' + requests.length + '），其余请稍后重试')
      }
      onClose(); showToast('已批量验收 ' + ok + ' 条任务'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }
  return (
    <motion.div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
      <motion.div onClick={e => e.stopPropagation()} initial={{ y: 24, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 12, opacity: 0 }} transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
        className="bg-surface rounded-[22px] p-6 w-full max-w-[560px] shadow-[0_30px_80px_rgba(93,64,28,.22)]">
        <div className="flex items-start justify-between">
          <div><span className="eyebrow">批量验收</span><h2 className="text-xl font-extrabold mt-1">确认全部验收通过</h2></div>
          <button onClick={onClose} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
        </div>
        <p className="text-ink-2 text-[14px] mt-4">将把 {requests.length} 条完成验收类任务全部验收通过（备注统一为「批量验收·老板快捷操作」）。紧急售后与审批类不在其中。</p>
        <p className="source-note mt-2">如有需要重点核实的，请取消后在列表中逐条处理。</p>
        <div className="flex justify-end mt-5"><button onClick={run} disabled={busy} className="btn-primary">{busy ? '处理中…' : '确认全部验收（' + requests.length + ' 条）'}</button></div>
      </motion.div>
    </motion.div>
  )
}

function RequestCard({ c, data, openRequest, quickDecision }) {
  const { r, task, wd } = c
  const approveNote = r.kind === 'completion' ? '验收通过（老板快捷操作）' : '同意本次申请（老板快捷操作）'
  const rejectNote = r.kind === 'completion' ? '内容不完整，请退回补交后重新提交' : '暂不同意本次申请，请补充依据后重新提交'
  return (
    <article className={'card request transition-transform duration-200 active:scale-[.99]' + (r.urgent ? ' urgent border-[#f3c48f] bg-gradient-to-br from-[#fff7ed] to-white' : '')}>
      {/* 卡片主体是单个真按钮：读屏不报嵌套交互；快捷按钮独立在按钮之外 */}
      <button className="w-full text-left bg-transparent border-0 p-0 cursor-pointer" aria-label={'查看事项：' + r.summary}
        onClick={() => openRequest(r)}>
        <div className="request-top flex items-center justify-between gap-2">
          <span className="kind text-xs font-bold text-accent-ink">{{ aftersale: '● 紧急售后', help: '◇ 员工求助', approval: '◈ 商品审批', completion: '✓ 完成验收' }[r.kind]}</span>
          {wd >= 1 && data.me.boss && <span className={'badge ' + (wd >= 2 ? 'badge-red' : 'badge-orange')}>{'已等待 ' + wd + ' 天' + (wd >= 2 && data.me.boss ? ' · 请尽快' : '')}</span>}
          <small className="text-muted text-xs">{dt(r.created)}</small>
        </div>
        <h3 className="font-bold mt-2 leading-relaxed">{r.summary}</h3>
        <small className="text-muted text-xs block mt-1">{task ? task.shop_ids.map(id => (data.shops.find(s => s.id === id)?.alias || '')).join(' / ') : ''}</small>
        <p className="text-ink-2 text-[13px] mt-2">提交人：{person(r.employee_id, data)} · 等待你的处理意见</p>
      </button>
      {c.quickable && (
        <div className="card-quick-actions flex items-center gap-2.5 mt-3">
          <button className="text-accent-ink text-[13px] bg-transparent border-0 font-bold" onClick={() => quickDecision(r, 'approve', approveNote)}>✓ {r.kind === 'completion' ? '验收通过' : '通过'}</button>
          <button className="text-muted text-[13px] bg-transparent border-0" onClick={() => quickDecision(r, 'reject', rejectNote)}>↩ 退回</button>
          <span className="text-line-strong">·</span>
          <span className="text-muted text-[11.5px]">点卡片可查看完整信息并写处理意见</span>
        </div>
      )}
      {!c.quickable && <span className={'badge mt-2 ' + (r.urgent ? 'badge-red' : '')}>{r.urgent ? '优先处理' : '查看详情后处理'}</span>}
    </article>
  )
}

function PlanFold({ data, refresh, showToast }) {
  const [open, setOpen] = useState(false)
  const [planTask, setPlanTask] = useState(null) // 记录处理结果的任务
  const mine = data.tasks.filter(t => (t.plan || t.startup_owner) && t.employee_id === data.me.id && t.status !== 'completed' && t.eligible_at <= data.server_time)
  if (!mine.length) return null
  const rows = mine.map(task => (
    <article key={task.id} className="message py-3 border-b border-line">
      <h3 className="font-bold">{task.title}</h3>
      <p className="text-muted text-[13px]">{task.plan?.trigger ? '事件发生时处理，未发生不需要完成' : '到期后请按实际情况处理'}</p>
      <button className="text-accent-ink text-[13px] bg-transparent border-0 mt-1" onClick={() => setPlanTask(task)}>查看并记录处理结果</button>
    </article>
  ))
  return (
    <>
      <section className="panel mt-5">
        <h3 className="font-bold mb-2">店主需要处理的计划任务</h3>
        {rows.length <= 3 ? rows : (
          <>
            <button onClick={() => setOpen(!open)} className="w-full flex items-center gap-2 min-h-[44px] font-bold text-ink-2 bg-surface-2 border border-line rounded-xl px-4">
              <span className="text-accent">{open ? '▾' : '▸'}</span>
              共 {rows.length} 条计划任务 · 最早到期 {Math.max(...mine.map(t => Math.max(0, Math.floor((data.server_time - (t.eligible_at || 0)) / 86400))))} 天
            </button>
            <AnimatePresence>{open && <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="mt-2">{rows}</motion.div>}</AnimatePresence>
          </>
        )}
      </section>
      {planTask && <OwnerPlanModal task={planTask} onClose={() => setPlanTask(null)} refresh={refresh} showToast={showToast} />}
    </>
  )
}

// ── 店主计划/新店任务：记录实际处理结果 ──
function OwnerPlanModal({ task, onClose, refresh, showToast }) {
  const [result, setResult] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (busy) return
    if (!result.trim()) { showToast('请填写实际处理结果', 'error'); return }
    setBusy(true)
    try {
      await post(task.startup_owner ? '/startup/' + task.id + '/complete' : '/plan/owner-complete/' + task.id, { result })
      onClose(); showToast('已记录处理结果'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }
  return (
    <motion.div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
      <motion.div onClick={e => e.stopPropagation()} initial={{ y: 24, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 12, opacity: 0 }} transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
        className="bg-surface rounded-[22px] p-6 w-full max-w-[650px] shadow-[0_30px_80px_rgba(93,64,28,.22)]">
        <div className="flex items-start justify-between">
          <div><span className="eyebrow">店主任务</span><h2 className="text-xl font-extrabold mt-1">查看并记录处理结果</h2></div>
          <button onClick={onClose} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
        </div>
        <h3 className="font-bold mt-3">{task.title}</h3>
        <p className="source-note mt-1 whitespace-pre-wrap">{task.plan?.instructions || task.daily?.instructions || task.instructions || ''}</p>
        {task.plan?.trigger && <p className="source-note mt-2">这是事件触发任务；事件未发生时不用完成。</p>}
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">实际处理结果（必填）
          <textarea value={result} onChange={e => setResult(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[95px] text-base bg-white" />
        </label>
        <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '保存中…' : '记录完成'}</button></div>
      </motion.div>
    </motion.div>
  )
}

function person(id, data) { return id === data.me.id ? '本人' : (data.employees.find(e => e.id === id)?.name || data.employees.find(e => e.id === id)?.username || '员工') }
