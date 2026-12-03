import { useState, useEffect, useCallback } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { names, duration } from '../lib/format.js'
import { api } from '../lib/api.js'
import { BatchApproveModal } from './BossHome.jsx'

// ── 任务记录：后端分页查询 /ops/tasks + 搜索防抖 + 状态计数徽章 + 老板批量验收 ──
export default function Records({ data, onOpenTask, showToast, refresh }) {
  const boss = data.me.boss
  const [status, setStatus] = useState('all')
  const [q, setQ] = useState('')
  const [debouncedQ, setDebouncedQ] = useState('')
  const [shop, setShop] = useState('')
  const [who, setWho] = useState('')
  const [items, setItems] = useState([])
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [hasMore, setHasMore] = useState(false)
  const [loading, setLoading] = useState(true)
  const [batchOpen, setBatchOpen] = useState(false)

  const bossPendingReqs = boss ? data.requests.filter(r => r.status === 'pending' && r.kind === 'completion') : []

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQ(q.trim()), 200)
    return () => clearTimeout(t)
  }, [q])

  const fetchPage = useCallback(async (targetPage, append = false) => {
    setLoading(true)
    try {
      const qs = new URLSearchParams({ status, page: String(targetPage), page_size: '24' })
      if (shop) qs.set('shop', shop)
      if (boss && who) qs.set('employee', who)
      if (debouncedQ) qs.set('q', debouncedQ)
      const res = await api('/ops/tasks?' + qs.toString())
      setItems(prev => (append ? [...prev, ...(res.items || [])] : (res.items || [])))
      setTotal(res.total || 0)
      setPage(res.page || targetPage)
      setHasMore(!!res.has_more)
    } catch (e) {
      showToast(e.message || '加载任务记录失败', 'error')
    } finally {
      setLoading(false)
    }
  }, [status, shop, who, debouncedQ, boss, showToast])

  useEffect(() => {
    fetchPage(1, false)
  }, [fetchPage, data.revision])

  const tabs = [['all', '全部'], ['active', '进行中'], ['submitted', '待验收'], ['completed', '已验收'], ['paused', '已暂缓'], ['awaiting_ack', '待回复']]
  const counts = data.task_counts || {}
  const waitDays = t => Math.max(0, Math.floor((data.server_time - (t.last_finished_at || t.eligible_at || 0)) / 86400))

  return (
    <div>
      <h2 className="sr-only">任务记录筛选与列表</h2>
      <div className="record-tools flex flex-wrap gap-2 mb-4">
        <input type="search" value={q} onChange={e => setQ(e.target.value)} placeholder="搜索任务标题（全历史分页检索）"
          className="flex-1 min-w-[240px] border border-line-strong rounded-[12px] px-3 py-2.5 text-sm bg-white/90" />
        <select value={shop} onChange={e => setShop(e.target.value)} className="border border-line-strong rounded-[12px] px-3 py-2.5 text-sm bg-white/90 min-w-[130px]">
          <option value="">全部店铺</option>
          {data.shops.map(s => <option key={s.id} value={s.id}>{s.alias} {s.name}</option>)}
        </select>
        {boss && (
          <select value={who} onChange={e => setWho(e.target.value)} className="border border-line-strong rounded-[12px] px-3 py-2.5 text-sm bg-white/90 min-w-[120px]">
            <option value="">全部员工</option>
            {data.employees.map(e => <option key={e.id} value={e.id}>{e.name || e.username}</option>)}
          </select>
        )}
      </div>
      <div className="tabs flex gap-2 flex-wrap mb-4">
        {tabs.map(([id, title]) => {
          const n = counts[id] ?? (id === 'all' ? data.tasks.length : data.tasks.filter(t => t.status === id).length)
          return (
            <button key={id} onClick={() => setStatus(id)}
              className={'px-3 py-2 rounded-xl text-sm font-semibold border transition-colors duration-200 ' + (status === id ? 'bg-accent-bg border-[#f3d9ae] text-accent-ink' : 'bg-surface border-line text-ink-2 hover:border-line-strong')}>
              {title}{n ? ` ${n}` : ''}
            </button>
          )
        })}
      </div>
      {boss && status === 'submitted' && bossPendingReqs.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 bg-accent-bg border border-[#f3d9ae] rounded-xl p-3 mb-3">
          <p className="text-[13px] text-accent-deep m-0">有 {bossPendingReqs.length} 条完成验收待处理，已按等待时间排序（最久的在最前）；15 分钟未确认系统会自动催办一次。</p>
          {bossPendingReqs.length > 1 && (
            <button className="btn-primary text-sm whitespace-nowrap" onClick={() => setBatchOpen(true)}>✓ 批量验收 {bossPendingReqs.length} 条</button>
          )}
        </div>
      )}
      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
        <AnimatePresence initial={false}>
          {items.map(task => (
            <motion.article key={task.id} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
              transition={{ duration: 0.16, ease: 'easeOut' }} role="button" tabIndex={0} className="card request cursor-pointer active:scale-[.99]"
              onClick={() => onOpenTask(task)} onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onOpenTask(task) } }}>
              <div className="flex items-center gap-2 flex-wrap">
                <span className={'badge ' + (task.status === 'completed' ? 'badge-green' : task.status === 'submitted' ? 'badge-orange' : '')}>{names[task.status]}</span>
                {boss && task.status === 'submitted' && (
                  <span className={'badge ' + (waitDays(task) >= 2 ? 'badge-red' : waitDays(task) >= 1 ? 'badge-orange' : '')}>
                    {`已等待 ${waitDays(task)} 天${waitDays(task) >= 2 ? ' · 请尽快' : ''}`}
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
      {!loading && items.length === 0 && <div className="empty py-10 text-center border border-dashed border-line-strong rounded-2xl text-muted">该条件下没有任务。换个筛选条件，或清空搜索。</div>}
      {hasMore && (
        <div className="text-center mt-5">
          <button className="btn text-sm" disabled={loading} onClick={() => fetchPage(page + 1, true)}>
            {loading ? '加载中…' : `加载更多（已显示 ${items.length} / ${total} 条）`}
          </button>
        </div>
      )}
      {batchOpen && <BatchApproveModal requests={bossPendingReqs} data={data} onClose={() => setBatchOpen(false)} refresh={refresh} showToast={showToast} />}
    </div>
  )
}

function person(id, data) { return id === data.me.id ? '本人' : (data.employees.find(e => e.id === id)?.name || data.employees.find(e => e.id === id)?.username || '员工') }
