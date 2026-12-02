import { useState, useEffect } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { Pause, HelpCircle } from 'lucide-react'
import { names, dt } from '../lib/format.js'
import { post } from '../lib/api.js'
import { localDailyDraft } from '../lib/drafts.js'
import ProductExceptionModal from '../components/ProductExceptionModal.jsx'
import ImageEvidencePicker from '../components/ImageEvidencePicker.jsx'
import { persistEvidence, evidenceIds } from '../lib/images.js'

// ── 员工首页：focus 卡（三主按钮全接通）+ 当日工作安排 + 后续任务队列 ──
export default function EmployeeHome({ data, refresh, showToast }) {
  const [showHistoryDaily, setShowHistoryDaily] = useState(false)
  const current = data.tasks.find(t => t.status === 'active' && t.employee_id === data.me.id)
  const today = new Date(data.server_time * 1000).toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' })
  const daily = data.tasks.filter(t => t.daily && (t.daily.day === today || !['completed', 'submitted', 'covered', 'retired', 'withdrawn'].includes(t.status)))
    .sort((a, b) => {
      const ca = ['covered', 'handoff'].includes(a.status) ? 1 : 0, cb = ['covered', 'handoff'].includes(b.status) ? 1 : 0
      return ca - cb || a.eligible_at - b.eligible_at || a.daily.kind - b.daily.kind
    })
  const queue = data.tasks.filter(t => !t.daily && ['queued', 'paused', 'interrupted', 'awaiting_ack', 'waiting'].includes(t.status)).sort((a, b) => (a.status === 'awaiting_ack' ? 0 : 1) - (b.status === 'awaiting_ack' ? 0 : 1) || a.eligible_at - b.eligible_at)
  const rank = t => t.status === 'awaiting_ack' ? 0 : (['paused', 'interrupted'].includes(t.status) ? 1 : t.eligible_at <= data.server_time ? 2 : 3)
  const [modal, setModal] = useState(null) // {type:'submit'|'pause'|'problem', task}
  const [acting, setActing] = useState(0) // 正在执行动作的任务 id

  const runAction = async (task, path, okText) => {
    if (acting) return
    setActing(task.id)
    try { await post(path, {}); showToast(okText || '已更新'); await refresh(true) }
    catch (e) { showToast(e.message, 'error') } finally { setActing(0) }
  }
  // 提交成功后的「开始下一项」入口：找到排队的下一项
  const nextEntry = submittedId => {
    const nt = data.tasks.find(t => t.id !== submittedId && t.status === 'queued'
      && (!t.daily || [4, 7].includes(t.daily.kind) || t.eligible_at <= data.server_time)
      && !data.tasks.some(x => x.status === 'active' && x.id !== submittedId))
    if (!nt) return
    showToast('提交成功；如下一项未自动开始，可点这里', 'info', {
      label: '开始下一项 ▸',
      run: async () => {
        try { await post('/tasks/' + nt.id + '/start', {}); showToast('已开始：' + nt.title); await refresh(true) }
        catch (e) { showToast(e.message, 'error'); await refresh(true) }
      }
    })
  }
  const navigate = v => { if (window.__v2Navigate) window.__v2Navigate(v) }

  return (
    <div>
      <div className="section-head flex justify-between items-center mb-4">
        <h2 className="text-xl font-extrabold before:content-['▍'] before:text-accent before:mr-1.5">正在处理</h2>
        <span className="badge bg-success-bg border-[#bfe3d0] text-success">先完成这一项</span>
      </div>
      {!current ? (
        <div className="empty py-10 text-center border border-dashed border-line-strong rounded-2xl text-muted">当前没有正在处理的任务。请查看下面的当日工作安排，或恢复暂缓的任务。</div>
      ) : (
        <div className="focus rounded-lg p-6 border border-[#f3d9ae]"
          style={{ background: 'linear-gradient(135deg,#fff7ec,#fdf1e0 60%,#fdecd4)', boxShadow: 'var(--shadow-soft, 0 8px 24px rgba(93,64,28,.07))' }}>
          <div className="flex items-center justify-between">
            <span className="eyebrow">当前任务</span>
            <span className="badge bg-white border-[#f3d9ae] text-accent-deep tabular-nums"><span className="inline-flex items-center gap-1.5"><span className="pulse-dot" />工作台计时进行中</span></span>
          </div>
          <h2 className="text-[34px] font-extrabold tracking-tight leading-tight mt-2 text-ink">{current.title}</h2>
          <div className="flex flex-wrap gap-2 mt-3">
            <span className="badge bg-white border-[#f3d9ae]">{shopsText(current, data)}</span>
            <span className="badge bg-white border-[#f3d9ae]">{current.daily ? '日常任务' : '临时任务'}</span>
            {current.urgent && <span className="badge badge-red">紧急插队</span>}
          </div>
          {current.daily?.instructions && (
            <details className="mt-4 bg-white/80 border border-[#f3d9ae] rounded-[10px] p-3" open={window.innerWidth >= 650}>
              <summary className="cursor-pointer font-bold text-ink-2">▼ 操作说明与交付要求</summary>
              <p className="text-ink-2 text-[15px] leading-relaxed mt-2 whitespace-pre-wrap">{current.daily.instructions}</p>
            </details>
          )}
          <div className="actions flex gap-3 mt-5 flex-wrap">
            <button className="btn-primary" onClick={() => setModal({ type: 'submit', task: current })}>填写结果并提交</button>
            <button className="btn" onClick={() => setModal({ type: 'pause', task: current })}><Pause className="w-4 h-4" />暂缓</button>
            <button className="btn" onClick={() => setModal({ type: current.daily?.kind === 3 ? 'exception' : 'problem', task: current })}><HelpCircle className="w-4 h-4" />遇到问题</button>
          </div>
          <p className="source-note mt-3">填写结果后提交，等待老板验收；提交后系统会安排下一项。</p>
        </div>
      )}
      {/* 当日工作安排：默认展示今日与紧急项，历史未结按需折叠 */}
      <section className="panel mt-5">
        <h3 className="font-bold mb-1">当日工作安排</h3>
        <p className="source-note mb-3">先处理正在进行中的任务；后续任务可以提前查看说明。</p>
        {(() => {
          const todayDaily = daily.filter(t => t.daily?.day === today || t.urgent || t.status === 'active')
          const historyDaily = daily.filter(t => !(t.daily?.day === today || t.urgent || t.status === 'active'))
          return (
            <>
              {todayDaily.length === 0 && historyDaily.length === 0 && <p className="text-muted">当日暂无安排。</p>}
              {todayDaily.length === 0 && historyDaily.length > 0 && <p className="text-muted text-sm mb-2">今日暂无新安排，下方有 {historyDaily.length} 项历史未结任务。</p>}
              {todayDaily.map(task => <DailyItem key={task.id} task={task} data={data} today={today} acting={acting} runAction={runAction} />)}
              {historyDaily.length > 0 && (
                <div className="mt-3 pt-3 border-t border-line">
                  <button type="button" onClick={() => setShowHistoryDaily(v => !v)} className="btn text-xs">
                    {showHistoryDaily ? '收起历史未结安排' : `展开历史未结安排（${historyDaily.length} 项）`}
                  </button>
                  {showHistoryDaily && (
                    <div className="mt-2">
                      {historyDaily.map(task => <DailyItem key={task.id} task={task} data={data} today={today} acting={acting} runAction={runAction} />)}
                    </div>
                  )}
                </div>
              )}
            </>
          )
        })()}
      </section>
      {/* 后续任务队列：四态 */}
      <section className="panel mt-5">
        <h3 className="font-bold mb-2">后续任务 · 不必来回切换</h3>
        {queue.length === 0 && <p className="text-muted">后续队列已清空</p>}
        <div className="space-y-2">
          {queue.map(task => <QueueItem key={task.id} task={task} data={data} rank={rank(task)} acting={acting} runAction={runAction} navigate={navigate} />)}
        </div>
      </section>
      {/* 任务动作弹窗 */}
      <AnimatePresence>
        {modal?.type === 'submit' && <SubmitModal key={modal.task.id} task={modal.task} data={data} onClose={() => setModal(null)} refresh={refresh} showToast={showToast} onNext={nextEntry} />}
      </AnimatePresence>
      {modal?.type === 'pause' && <PauseModal key={modal.task.id} task={modal.task} onClose={() => setModal(null)} refresh={refresh} showToast={showToast} />}
      {modal?.type === 'problem' && <ProblemModal key={modal.task.id} task={modal.task} data={data} onClose={() => setModal(null)} refresh={refresh} showToast={showToast}
        onException={kind => setModal({ type: 'exception', task: modal.task, presetKind: kind })} />}
      {modal?.type === 'exception' && <ProductExceptionModal key={modal.task.id + (modal.presetKind || '')} task={modal.task} data={data} presetKind={modal.presetKind} onClose={() => setModal(null)} refresh={refresh} showToast={showToast} />}
    </div>
  )
}

function shopsText(task, data) {
  return (task.shop_ids || []).map(id => data.shops.find(s => s.id === id)?.alias || '').filter(Boolean).join(' / ') || '全店'
}

function DailyItem({ task, data, today, acting, runAction }) {
  const [open, setOpen] = useState(false)
  const canStart = task.status === 'queued' && !data.tasks.some(t => t.status === 'active')
    && (task.eligible_at <= data.server_time || [4, 7].includes(task.daily.kind))
  return (
    <div className={'rounded-xl border p-3 my-2 ' + (task.status === 'active' ? 'border-accent bg-accent-bg' : ['covered', 'handoff'].includes(task.status) ? 'opacity-70 border-line bg-surface-2' : 'border-line bg-surface-2')}>
      <button className="w-full flex items-center gap-2 text-left min-h-[44px]" onClick={() => setOpen(!open)}>
        <span className="text-accent">{open ? '▾' : '▸'}</span>
        <span className="font-semibold text-ink">{dt(task.eligible_at)} · {task.title} · {names[task.status]}</span>
      </button>
      {open && (
        <div className="mt-2 pl-5">
          <p className="source-note">{task.daily.instructions}</p>
          <ul className="list-disc pl-5 text-[12px] text-ink-2 mt-1">{task.daily.criteria.map((c, i) => <li key={i}>{c}</li>)}</ul>
          <div className="flex gap-2 mt-2">
            {canStart && <button className="btn text-sm" disabled={acting === task.id} onClick={() => runAction(task, '/tasks/' + task.id + '/start', '已开始：' + task.title)}>开始处理</button>}
            {['paused', 'interrupted'].includes(task.status) && (
              <button className="btn text-sm" disabled={acting === task.id} onClick={() => runAction(task, '/tasks/' + task.id + '/resume', '已恢复：' + task.title)}>恢复任务</button>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

function QueueItem({ task, data, acting, runAction, navigate }) {
  const future = task.status === 'queued' && task.eligible_at > data.server_time
  return (
    <article className={'queue-item border rounded-[10px] px-3 py-2.5 ' + (future ? 'future-task border-2 border-dashed border-line' : 'border-line bg-surface-2')}>
      <div className="flex items-center gap-2 flex-wrap">
        <span className="badge">{names[task.status]}</span>
        <h3 className="font-bold text-[14px]">{task.title}</h3>
        <small className="text-muted text-xs">{(task.shop_ids || []).map(id => data.shops.find(s => s.id === id)?.alias).filter(Boolean).join(' / ')}</small>
      </div>
      {task.deadline_at && <p className="source-note mt-1">截止时间：{dt(task.deadline_at, 'full')}</p>}
      {task.pause_reason && <p className="source-note mt-1">{task.pause_reason} · 已知进度：{task.progress || '—'}</p>}
      {task.status === 'awaiting_ack' && (
        <div className="mt-2">
          <p className="text-[13px] bg-accent-bg border border-[#f3d9ae] rounded-lg p-2 text-ink-2">老板回复了此任务的处理意见，请在消息中查看并确认。</p>
          <button className="text-accent-ink text-[13px] bg-transparent border-0 mt-1" onClick={() => navigate('messages')}>查看老板回复并确认 ▸</button>
        </div>
      )}
      {task.status === 'queued' && (
        data.me.today_off
          ? <p className="source-note mt-1">🛌 今日休班 · 恢复上班后此任务自动开始</p>
          : future
            ? <p className="source-note mt-1">📅 将于 {dt(task.eligible_at, 'full')} 自动进入执行，无需手动操作</p>
            : <p className="source-note mt-1">⏳ 排队中 · 当前任务完成后自动开始</p>
      )}
      {['paused', 'interrupted'].includes(task.status) && (
        <button className="btn text-sm mt-2" disabled={acting === task.id} onClick={() => runAction(task, '/tasks/' + task.id + '/resume', '已恢复：' + task.title)}>恢复任务</button>
      )}
    </article>
  )
}

// ── 填写结果并提交：日常任务按 kind 出表单（1 检查 / 2 巡检 / 4 上架 / 5 复盘），临时任务填实际结果 ──
function SubmitModal({ task, data, onClose, refresh, showToast, onNext }) {
  const daily = task.daily
  const kind = daily?.kind
  const draftKey = String(data.me.id) + ':' + task.id
  const serverDraft = daily?.draft || {}
  const [note, setNote] = useState(serverDraft.note || '')
  const [stageIds, setStageIds] = useState(() => new Set(serverDraft.stage_ids || []))
  const [result, setResult] = useState('') // 非日常任务
  const [entries, setEntries] = useState([]) // 日常任务提交截图
  const [busy, setBusy] = useState(false)
  const [shopState, setShopState] = useState(() => {
    const m = {}
    for (const id of task.shop_ids || []) {
      const saved = (serverDraft.shops || []).find(x => x.shop_id === id) || {}
      m[id] = kind === 4
        ? { listed: saved.listed ?? '', delisted: saved.delisted ?? '', reason: saved.reason || '', low: !!saved.low_efficiency_confirmed }
        : { checked: !!saved.checked, result: saved.result || 'no_new', cases: new Set(saved.case_ids || []) }
    }
    return m
  })
  // 本机草稿：进入时读取（覆盖服务器草稿），修改后 600ms 防抖保存
  useEffect(() => {
    localDailyDraft(draftKey).then(local => {
      if (!local?.value) return
      const v = local.value
      if (v.note != null) setNote(v.note)
      if (v.stage_ids) setStageIds(new Set(v.stage_ids))
      if (v.shops) setShopState(prev => {
        const m = { ...prev }
        for (const row of v.shops) {
          if (!m[row.shop_id]) continue
          m[row.shop_id] = kind === 4
            ? { listed: row.listed ?? m[row.shop_id].listed, delisted: row.delisted ?? m[row.shop_id].delisted, reason: row.reason ?? m[row.shop_id].reason, low: !!row.low_efficiency_confirmed }
            : { checked: !!row.checked, result: row.result || m[row.shop_id].result, cases: new Set(row.case_ids || [...m[row.shop_id].cases]) }
        }
        return m
      })
    }).catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  // 日常任务：草稿自动保存（原版「已填写的内容会自动保存」承诺）
  useEffect(() => {
    if (!daily) return
    const t = setTimeout(() => {
      const value = {
        shops: (task.shop_ids || []).map(id => {
          const st = shopState[id]
          if (!st) return { shop_id: id }
          return kind === 4
            ? { shop_id: id, listed: st.listed, delisted: st.delisted, reason: st.reason, low_efficiency_confirmed: st.low }
            : { shop_id: id, checked: st.checked, result: st.result, case_ids: [...st.cases] }
        }),
        note, stage_ids: [...stageIds]
      }
      localDailyDraft(draftKey, value).catch(() => {})
    }, 600)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [note, shopState, stageIds])

  const stages = (daily?.startup || []).filter(s => s.id && s.status === 'pending')
  const shops = (task.shop_ids || []).map(id => ({ id, shop: data.shops.find(s => s.id === id) }))
  const openCases = shopId => (data.business?.cases || []).filter(c => c.shop_id === shopId && c.status !== 'closed')
  const todayRows = kind === 5 ? data.tasks.filter(t => t.id !== task.id && (t.daily?.day === daily.day || (['queued', 'active', 'paused', 'interrupted', 'waiting', 'awaiting_ack', 'submitted'].includes(t.status) && t.eligible_at <= data.server_time))) : []

  const submit = async () => {
    if (busy) return
    setBusy(true)
    try {
      if (daily) {
        const rows = []
        for (const id of task.shop_ids || []) {
          const st = shopState[id] || {}
          if (kind === 1) rows.push({ shop_id: id, checked: !!st.checked })
          else if (kind === 2) rows.push({ shop_id: id, checked: !!st.checked, result: st.result || 'no_new', case_ids: [...(st.cases || [])] })
          else if (kind === 4) {
            if (st.delisted === '' || st.delisted === undefined) throw new Error('请填写每家店符合条件的下架数量（没有填 0）')
            rows.push({ shop_id: id, listed: st.listed === '' ? null : Number(st.listed), delisted: Number(st.delisted), reason: st.reason, low_efficiency_confirmed: !!st.low })
          }
        }
        const persisted = await persistEvidence(entries, task.id, data.me.id)
        await post('/daily/' + task.id + '/submit', { shops: rows, note, stage_ids: [...stageIds], evidence_ids: evidenceIds(persisted) })
        try { await localDailyDraft(draftKey, null) } catch (e) {}
      } else {
        if (!result.trim()) throw new Error('请填写实际操作结果')
        await post('/tasks/' + task.id + '/complete', { result })
      }
      onClose()
      showToast(daily ? '已提交，等待老板验收' : '已提交验收')
      await refresh(true)
      onNext(task.id)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }

  return (
    <motion.div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
      <motion.div onClick={e => e.stopPropagation()} initial={{ y: 24, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 12, opacity: 0 }} transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
        className="bg-surface rounded-[22px] p-6 w-full max-w-[650px] max-h-[85dvh] overflow-auto shadow-[0_30px_80px_rgba(93,64,28,.22)]">
        <div className="flex items-start justify-between">
          <div><span className="eyebrow">提交验收</span><h2 className="text-xl font-extrabold mt-1">{task.title}</h2></div>
          <button onClick={onClose} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
        </div>
        {daily?.instructions && <p className="source-note mt-2 whitespace-pre-wrap">{daily.instructions}</p>}
        {/* 新店阶段勾选 */}
        {stages.length > 0 && (
          <div className="mt-4 space-y-2">
            <h3 className="font-bold text-[14px]">新店阶段（完成的勾上）</h3>
            {stages.map(s => {
              const shop = data.shops.find(x => x.id === s.shop_id)
              return (
                <label key={s.id} className={'flex items-start gap-2 text-[13px] text-ink-2 p-2 rounded-lg border ' + (stageIds.has(s.id) ? 'bg-accent-bg border-[#f3d9ae]' : 'bg-surface-2 border-line')}>
                  <input type="checkbox" checked={stageIds.has(s.id)} onChange={() => setStageIds(prev => { const n = new Set(prev); n.has(s.id) ? n.delete(s.id) : n.add(s.id); return n })} className="mt-0.5 accent-[#d97706]" />
                  <span>{(s.stage_type === 'legacy' ? '三店阶段' : (shop?.alias || '店铺') + ' · 新店') + '第' + s.day + '天：' + s.instruction}</span>
                </label>
              )
            })}
          </div>
        )}
        {/* kind 1 / 2 / 4：逐店填写 */}
        {[1, 2, 4].includes(kind) && shops.map(({ id, shop }) => {
          const st = shopState[id]
          if (!st) return null
          return (
            <section key={id} className="mt-4 bg-surface-2 border border-line rounded-xl p-4">
              <h3 className="font-bold text-[14px]">{shop?.alias} {shop?.name}</h3>
              {(kind === 1 || kind === 2) && (
                <label className="flex items-center gap-2 mt-2 text-sm font-semibold text-ink-2">
                  <input type="checkbox" checked={st.checked} onChange={e => setShopState(m => ({ ...m, [id]: { ...st, checked: e.target.checked } }))} className="accent-[#d97706]" />
                  本店已检查
                </label>
              )}
              {kind === 2 && (
                <div className="mt-2 space-y-2">
                  <label className="block text-[13px] font-semibold text-ink-2">本店巡检结果
                    <select value={st.result} onChange={e => setShopState(m => ({ ...m, [id]: { ...st, result: e.target.value } }))} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-base bg-white">
                      <option value="no_new">无新增售后</option>
                      <option value="found">发现售后，已建立或关联案件</option>
                    </select>
                  </label>
                  {openCases(id).length > 0 && (
                    <div>
                      <p className="text-[13px] font-semibold text-ink-2 mb-1">关联本店未结案件</p>
                      {openCases(id).map(c => (
                        <label key={c.id} className="flex items-center gap-2 text-[13px] text-ink-2 py-1">
                          <input type="checkbox" checked={st.cases.has(c.id)} onChange={() => setShopState(m => {
                            const n = new Set(m[id].cases); n.has(c.id) ? n.delete(c.id) : n.add(c.id)
                            return { ...m, [id]: { ...st, cases: n } }
                          })} className="accent-[#d97706]" />
                          案件 {c.application_ref}
                        </label>
                      ))}
                    </div>
                  )}
                </div>
              )}
              {kind === 4 && (
                <div className="mt-2 grid grid-cols-2 gap-3">
                  <label className="block text-[13px] font-semibold text-ink-2">实际成功上架数量（可选，未核验请留空）
                    <input type="number" min="0" value={st.listed} onChange={e => setShopState(m => ({ ...m, [id]: { ...st, listed: e.target.value } }))} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-base bg-white" />
                  </label>
                  <label className="block text-[13px] font-semibold text-ink-2">符合条件的下架数量（必填，没有填 0）
                    <input type="number" min="0" value={st.delisted} onChange={e => setShopState(m => ({ ...m, [id]: { ...st, delisted: e.target.value } }))} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-base bg-white" />
                  </label>
                  <label className="block text-[13px] font-semibold text-ink-2 col-span-2">截图无法提供的原因或异常说明
                    <textarea value={st.reason} onChange={e => setShopState(m => ({ ...m, [id]: { ...st, reason: e.target.value } }))} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 min-h-[60px] text-base bg-white" />
                  </label>
                  <label className="flex items-start gap-2 text-[13px] text-ink-2 col-span-2">
                    <input type="checkbox" checked={st.low} onChange={e => setShopState(m => ({ ...m, [id]: { ...st, low: e.target.checked } }))} className="mt-0.5 accent-[#d97706]" />
                    已核实低效下架商品满7天，数据完整且零曝光零点击
                  </label>
                </div>
              )}
            </section>
          )
        })}
        {/* kind 5 复盘：当日事项一览 */}
        {kind === 5 && (
          <div className="mt-4 bg-surface-2 border border-line rounded-xl p-4">
            <h3 className="font-bold text-[14px] mb-1">今天的任务和未结事项</h3>
            {todayRows.map(t => <p key={t.id} className="source-note">{t.title} · {names[t.status]}</p>)}
            {(data.business?.cases || []).filter(c => c.status !== 'closed').map(c => <p key={c.id} className="source-note">未结售后：{c.application_ref} · {c.next_action}</p>)}
            {data.requests.filter(r => r.status === 'pending').map(r => <p key={r.id} className="source-note">待处理事项：{r.summary}</p>)}
          </div>
        )}
        {/* 非日常任务：实际执行结果 */}
        {!daily && (
          <label className="block text-[13px] font-semibold text-ink-2 mt-4">实际操作结果（必填）
            <textarea value={result} onChange={e => setResult(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[95px] text-base bg-white" />
          </label>
        )}
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">{kind === 5 ? '补充遗漏和下一步' : daily ? '补充情况（可选）' : '补充说明（可选）'}
          <textarea value={note} onChange={e => setNote(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[80px] text-base bg-white" />
        </label>
        {daily && <ImageEvidencePicker entries={entries} onChange={setEntries} taskId={task.id} label="结果截图（选填）" hint="货架、商品页或完成情况的截图；最多4张，总计2MB。" />}
        <p className="source-note mt-2">已填写的内容会自动保存在本机；提交前无需再手动保存。</p>
        <div className="flex justify-end mt-4">
          <button onClick={submit} disabled={busy} className="btn-primary">{busy ? '提交中…' : '提交老板验收'}</button>
        </div>
      </motion.div>
    </motion.div>
  )
}

// ── 暂缓：原因 + 已知进度；提交后系统推荐下一项 ──
function PauseModal({ task, onClose, refresh, showToast }) {
  const [reason, setReason] = useState('')
  const [progress, setProgress] = useState(task.progress || '')
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (busy) return
    if (!reason.trim()) { showToast('请填写暂缓原因', 'error'); return }
    if (!progress.trim()) { showToast('请填写已知进度', 'error'); return }
    setBusy(true)
    try {
      await post('/tasks/' + task.id + '/pause', { reason, progress })
      onClose(); showToast('已暂缓；系统会先推荐下一项'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }
  return (
    <motion.div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
      <motion.div onClick={e => e.stopPropagation()} initial={{ y: 24, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 12, opacity: 0 }} transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
        className="bg-surface rounded-[22px] p-6 w-full max-w-[650px] shadow-[0_30px_80px_rgba(93,64,28,.22)]">
        <div className="flex items-start justify-between">
          <div><span className="eyebrow">保留进度</span><h2 className="text-xl font-extrabold mt-1">暂缓当前任务</h2></div>
          <button onClick={onClose} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
        </div>
        <p className="text-muted text-[13px] mt-2">{task.title}</p>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">暂缓原因（必填）
          <input value={reason} onChange={e => setReason(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">已知进度（必填）
          <textarea value={progress} onChange={e => setProgress(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[80px] text-base bg-white" />
        </label>
        <p className="source-note mt-2">原任务会保留，系统先推荐下一项。暂停时间不计入工作台处理时长。</p>
        <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '保存中…' : '保存暂缓'}</button></div>
      </motion.div>
    </motion.div>
  )
}

// ── 遇到问题：交给老板决定（求助/紧急售后/审批；kind=7 先分流商品异常申报；日常任务按原版语义只出求助） ──
function ProblemModal({ task, data, onClose, refresh, showToast, onException }) {
  const isDaily = !!task.daily
  const kinds = isDaily ? [['help', '需老板处理的问题']] : [['help', '普通求助'], ['aftersale', '紧急售后'], ['approval', '商品利润/调价审批']]
  // kind=7（货源）先选择：商品价格/预售走独立异常申报，其余进普通求助表单
  const [route, setRoute] = useState(isDaily && task.daily.kind === 7 ? 'choice' : 'form')
  const [kind, setKind] = useState('help')
  const [summary, setSummary] = useState('')
  const [urgent, setUrgent] = useState(false)
  const [entries, setEntries] = useState([])
  const scoped = isDaily && [1, 2, 4, 7].includes(task.daily.kind)
  const [shop, setShop] = useState('')
  const [deadline, setDeadline] = useState('')
  const [prod, setProd] = useState({ product_name: '', sku: '', order_ref: '', url: '', advice: '' })
  const [costs, setCosts] = useState({ sale_price: '', purchase_cost: '', platform_fee: '', fulfillment_cost: '', advertising_cost: '' })
  const [busy, setBusy] = useState(false)

  const submit = async () => {
    if (busy) return
    if (!summary.trim()) { showToast('请填写情况说明', 'error'); return }
    if (kind === 'approval' && !prod.product_name.trim()) { showToast('请填写商品完整名称', 'error'); return }
    if (scoped && !shop) { showToast('请选择涉及店铺', 'error'); return }
    setBusy(true)
    try {
      const detail = kind === 'approval'
        ? {
            product_name: prod.product_name, sku: prod.sku, order_ref: prod.order_ref || '', url: prod.url || '',
            costs: Object.fromEntries(Object.entries(costs).map(([k, v]) => [k, v === '' ? null : Number(v)])),
            employee_advice: prod.advice
          }
        : { description: summary }
      if (scoped) { detail.shop_id = shop; detail.deadline_at = deadline || null }
      const persisted = await persistEvidence(entries, task.id, data.me.id)
      if (persisted.some(x => x.id)) detail.evidence_ids = evidenceIds(persisted)
      await post('/tasks/' + task.id + '/problem', { kind, summary, detail, urgent })
      onClose(); showToast(urgent ? '已提交紧急求助，老板会收到' : '已提交给老板'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }

  // kind=7 分流选择视图
  if (route === 'choice') {
    return (
      <motion.div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
        <motion.div onClick={e => e.stopPropagation()} initial={{ y: 24, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 12, opacity: 0 }} transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
          className="bg-surface rounded-[22px] p-6 w-full max-w-[520px] shadow-[0_30px_80px_rgba(93,64,28,.22)]">
          <div className="flex items-start justify-between">
            <div><span className="eyebrow">交给老板决定</span><h2 className="text-xl font-extrabold mt-1">这是哪类货源问题？</h2></div>
            <button onClick={onClose} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
          </div>
          <p className="text-muted text-[13px] mt-2">{task.title}</p>
          <div className="grid gap-2 mt-4">
            <button className="btn-primary" onClick={() => onException('price_change')}>商品价格要调整（按老板最终售价执行）</button>
            <button className="btn-primary" onClick={() => onException('presale')}>预售商品异常（保留/下架/删除）</button>
            <button className="btn" onClick={() => setRoute('form')}>其他货源问题（普通求助）</button>
          </div>
          <p className="source-note mt-3">前两类会生成独立审批事项，老板单独处理，不阻塞当前任务；选「其他」则本任务转入等待老板回复。</p>
        </motion.div>
      </motion.div>
    )
  }

  return (
    <motion.div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
      <motion.div onClick={e => e.stopPropagation()} initial={{ y: 24, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 12, opacity: 0 }} transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
        className="bg-surface rounded-[22px] p-6 w-full max-w-[650px] max-h-[85dvh] overflow-auto shadow-[0_30px_80px_rgba(93,64,28,.22)]">
        <div className="flex items-start justify-between">
          <div><span className="eyebrow">交给老板决定</span><h2 className="text-xl font-extrabold mt-1">遇到什么问题？</h2></div>
          <button onClick={onClose} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
        </div>
        <p className="text-muted text-[13px] mt-2">{task.title}</p>
        {!isDaily && (
          <label className="block text-[13px] font-semibold text-ink-2 mt-4">问题类型
            <select value={kind} onChange={e => setKind(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
              {kinds.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
        )}
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">情况说明（必填）
          <textarea value={summary} onChange={e => setSummary(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[95px] text-base bg-white" />
        </label>
        {scoped && (
          <>
            <label className="block text-[13px] font-semibold text-ink-2 mt-4">涉及店铺（必选）
              <select value={shop} onChange={e => setShop(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
                <option value="">请选择</option>
                {(task.shop_ids || []).map(id => {
                  const s = data.shops.find(x => x.id === id)
                  return <option key={id} value={id}>{(s?.alias || '') + ' ' + (s?.name || '店铺')}</option>
                })}
              </select>
            </label>
            <label className="block text-[13px] font-semibold text-ink-2 mt-4">平台实际截止时间（没有或未核实可留空）
              <input type="datetime-local" value={deadline} onChange={e => setDeadline(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
            </label>
            <p className="source-note mt-2">按平台实际显示填写截止时间；未核实不应猜测。临期事项会提醒老板。</p>
          </>
        )}
        {kind === 'approval' && (
          <div className="mt-4 bg-surface-2 border border-line rounded-xl p-4 space-y-3">
            <h3 className="font-bold text-[14px]">商品与费用（审批不自动调价，仅记录意见）</h3>
            <label className="block text-[13px] font-semibold text-ink-2">商品完整名称
              <input value={prod.product_name} onChange={e => setProd(p => ({ ...p, product_name: e.target.value }))} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-base bg-white" />
            </label>
            <div className="grid grid-cols-2 gap-3">
              <label className="block text-[13px] font-semibold text-ink-2">SKU / 商品编号
                <input value={prod.sku} onChange={e => setProd(p => ({ ...p, sku: e.target.value }))} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-base bg-white" />
              </label>
              <label className="block text-[13px] font-semibold text-ink-2">关联订单（可选，勿填客户个人信息）
                <input value={prod.order_ref} onChange={e => setProd(p => ({ ...p, order_ref: e.target.value }))} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-base bg-white" />
              </label>
            </div>
            <label className="block text-[13px] font-semibold text-ink-2">商品或证据链接（可选）
              <input value={prod.url} onChange={e => setProd(p => ({ ...p, url: e.target.value }))} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-base bg-white" />
            </label>
            <div className="grid grid-cols-2 gap-3">
              {Object.entries(costs).map(([k, v]) => (
                <label key={k} className="block text-[13px] font-semibold text-ink-2">
                  {{ sale_price: '当前售价', purchase_cost: '采购成本', platform_fee: '平台费用', fulfillment_cost: '仓配/物流', advertising_cost: '广告分摊' }[k]}
                  <input type="number" step="0.01" min="0" placeholder="未知留空，不等于零" value={v}
                    onChange={e => setCosts(c => ({ ...c, [k]: e.target.value }))}
                    className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-base bg-white" />
                </label>
              ))}
            </div>
            <label className="block text-[13px] font-semibold text-ink-2">员工建议
              <textarea value={prod.advice} onChange={e => setProd(p => ({ ...p, advice: e.target.value }))} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 min-h-[60px] text-base bg-white" />
            </label>
            <p className="source-note">费用为员工填报，未知项目会明确标记未核实；审批不自动调价。</p>
          </div>
        )}
        <label className="flex items-center gap-2 mt-4 text-sm font-semibold text-ink-2">
          <input type="checkbox" checked={urgent} onChange={e => setUrgent(e.target.checked)} className="accent-[#d97706]" />
          需要老板立即处理（紧急求助）
        </label>
        <ImageEvidencePicker entries={entries} onChange={setEntries} taskId={task.id} label="相关截图（选填）" hint="帮助老板了解情况的截图；最多4张，总计2MB。" />
        <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '提交中…' : '提交给老板'}</button></div>
      </motion.div>
    </motion.div>
  )
}
