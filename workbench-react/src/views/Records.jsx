import { useState, useMemo } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { names, dt, duration } from '../lib/format.js'
import { BatchApproveModal } from './BossHome.jsx'

// ── 任务记录：搜索/tab（含「进行中」）/待验收分流徽章/卡片墙/老板批量验收 ──
export default function Records({ data, onOpenTask, showToast, refresh }) {
  const boss = data.me.boss
  const [status, setStatus] = useState('all')
  const [q, setQ] = useState('')
  const [shop, setShop] = useState('')
  const [who, setWho] = useState('')
  const [limit, setLimit] = useState(20)
  const [batchOpen, setBatchOpen] = useState(false)
  // 完成验收类待处理请求（批量验收目标；紧急售后与审批类不在其中）
  const bossPendingReqs = boss ? data.requests.filter(r => r.status === 'pending' && r.kind === 'completion') : []

  const matched = useMemo(() => {
    let rows = data.tasks.filter(t => {
      if (status !== 'all' && t.status !== status) return false
      if (shop && !(t.shop_ids || []).includes(shop)) return false
      if (boss && who && String(t.employee_id) !== who) return false
      if (q) {
        const hay = ((t.title || '') + ' ' + (t.shop_ids || []).map(id => data.shops.find(s => s.id === id)?.alias || '').join(' ') + ' ' + person(t.employee_id, data)).toLowerCase()
        if (!hay.includes(q.toLowerCase())) return false
      }
      return true
    })
    if (status === 'submitted') rows = rows.slice().sort((a, b) => (a.last_finished_at || a.eligible_at) - (b.last_finished_at || b.eligible_at))
    return rows
  }, [data, status, q, shop, who, boss])

  const tabs = [['all', '全部'], ['active', '进行中'], ['submitted', '待验收'], ['completed', '已验收'], ['paused', '已暂缓'], ['awaiting_ack', '待回复']]
  const waitDays = t => Math.max(0, Math.floor((data.server_time - (t.last_finished_at || t.eligible_at || 0)) / 86400))

  return (
    <div>
      <div className="record-tools flex flex-wrap gap-2 mb-4">
        <input type="search" value={q} onChange={e => { setQ(e.target.value); setLimit(20) }} placeholder="搜索任务标题、店铺或员工"
          className="flex-1 min-w-[240px] border border-line-strong rounded-[10px] px-3 py-2.5 text-sm bg-white" />
        <select value={shop} onChange={e => setShop(e.target.value)} className="border border-line-strong rounded-[10px] px-3 py-2.5 text-sm bg-white min-w-[130px]">
          <option value="">全部店铺</option>
          {data.shops.map(s => <option key={s.id} value={s.id}>{s.alias} {s.name}</option>)}
        </select>
        {boss && (
          <select value={who} onChange={e => setWho(e.target.value)} className="border border-line-strong rounded-[10px] px-3 py-2.5 text-sm bg-white min-w-[120px]">
            <option value="">全部员工</option>
            {data.employees.map(e => <option key={e.id} value={e.id}>{e.name || e.username}</option>)}
          </select>
        )}
      </div>
      <div className="tabs flex gap-2 flex-wrap mb-4">
        {tabs.map(([id, title]) => {
          const n = id === 'all' ? data.tasks.length : data.tasks.filter(t => t.status === id).length
          return (
            <button key={id} onClick={() => { setStatus(id); setLimit(20) }}
              className={'px-3 py-2 rounded-xl text-sm font-semibold border transition-colors duration-200 ' + (status === id ? 'bg-accent-bg border-[#f3d9ae] text-accent-ink' : 'bg-surface border-line text-ink-2 hover:border-line-strong')}>
              {title}{n ? ` ${n}` : ''}
            </button>
          )
        })}
      </div>
      {/* 待验收专属操作条（老板视角）：等待排序 + 分类批量验收 */}
      {boss && status === 'submitted' && bossPendingReqs.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 bg-accent-bg border border-[#f3d9ae] rounded-xl p-3 mb-3">
          <p className="text-[13px] text-accent-deep m-0">有 {bossPendingReqs.length} 条完成验收待处理，已按等待时间排序（最久的在最前）；15 分钟未确认系统会自动催办一次。</p>
          {bossPendingReqs.length > 1 && (
            <button className="btn-primary text-sm whitespace-nowrap" onClick={() => setBatchOpen(true)}>✓ 批量验收 {bossPendingReqs.length} 条</button>
          )}
        </div>
      )}
      {boss && status === 'submitted' && matched.length > 20 && bossPendingReqs.length === 0 && (
        <p className="note bg-accent-bg border border-[#f3d9ae] rounded-xl p-3 text-[13px] text-accent-deep mb-3">
          积压较多（{matched.length} 条）：已按等待时间排序，建议先处理最久未验收的几条。
        </p>
      )}
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        <AnimatePresence initial={false}>
          {matched.slice(0, limit).map(task => (
            <motion.article key={task.id} layout initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
              transition={{ duration: 0.2, ease: 'easeOut' }} className="card request cursor-pointer active:scale-[.99]"
              onClick={() => onOpenTask(task)}>
              <div className="flex items-center gap-2 flex-wrap">
                <span className={'badge ' + (task.status === 'completed' ? 'badge-green' : task.status === 'submitted' ? 'badge-orange' : '')}>{names[task.status]}</span>
                {boss && task.status === 'submitted' && (
                  <span className={'badge ' + (waitDays(task) >= 2 ? 'badge-red' : waitDays(task) >= 1 ? 'badge-orange' : '')}>
                    {boss ? `已等待 ${waitDays(task)} 天${waitDays(task) >= 2 ? ' · 请尽快' : ''}` : ''}
                  </span>
                )}
                {!boss && task.status === 'submitted' && waitDays(task) >= 1 && <span className="badge">等待老板验收 · 第 {waitDays(task)} 天</span>}
              </div>
              <h3 className="font-bold mt-2 leading-relaxed">{task.title}</h3>
              <small className="text-muted text-xs block mt-1">{(task.shop_ids || []).map(id => data.shops.find(s => s.id === id)?.alias).filter(Boolean).join(' / ')}</small>
              {boss && <small className="text-muted text-xs block">负责：{person(task.employee_id, data)} · 工作台计时 {duration(task.processing_seconds)} · {task.engine_id ? '已同步' : '同步中'}</small>}
            </motion.article>
          ))}
        </AnimatePresence>
      </div>
      {matched.length === 0 && <div className="empty py-10 text-center border border-dashed border-line-strong rounded-2xl text-muted">该条件下没有任务。换个筛选条件，或清空搜索。</div>}
      {matched.length > limit && (
        <div className="text-center mt-4">
          <button className="btn text-sm" onClick={() => setLimit(limit + 20)}>加载更多（还有 {matched.length - limit} 条）</button>
        </div>
      )}
      {batchOpen && <BatchApproveModal requests={bossPendingReqs} data={data} onClose={() => setBatchOpen(false)} refresh={refresh} showToast={showToast} />}
    </div>
  )
}

function person(id, data) { return id === data.me.id ? '本人' : (data.employees.find(e => e.id === id)?.name || data.employees.find(e => e.id === id)?.username || '员工') }
