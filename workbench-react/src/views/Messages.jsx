import { useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { dt } from '../lib/format.js'

// ── 消息页（A+B 组合）：默认只看待确认，历史走「查看历史」开关 + 搜索 ──
export default function Messages({ data, onAck }) {
  const unreadAll = data.notifications.filter(n => n.confirmed_at === null)
  const confirmedAll = data.notifications.filter(n => n.confirmed_at !== null)
  const replyCount = unreadAll.filter(n => n.kind === 'reply').length
  const [showHistory, setShowHistory] = useState(false)

  // 源头聚合：同标题+正文合并为一条摘要（不再要求相邻）
  const groups = []
  const byKey = new Map()
  for (const n of unreadAll) {
    const key = n.title + '\n' + n.body
    if (byKey.has(key)) byKey.get(key).items.push(n)
    else { const g = { title: n.title, body: n.body, items: [n] }; byKey.set(key, g); groups.push(g) }
  }

  return (
    <div>
      <div className="section-head flex justify-between items-center mb-4">
        <h2 className="text-xl font-extrabold before:content-['▍'] before:text-accent before:mr-1.5">站内消息 · 确认收到不等于完成</h2>
        {unreadAll.length > 1 && (
          <button className="btn-primary" onClick={() => onAck.batch(unreadAll)}>全部收到（{unreadAll.length} 条）</button>
        )}
      </div>
      {replyCount > 0 && (
        <p className="note bg-accent-bg border border-[#f3d9ae] rounded-xl p-3 text-[13px] text-accent-deep mb-3">
          注意：未读中有 {replyCount} 条老板回复（退回意见通常在这里），建议看完内容再确认。
        </p>
      )}
      <section className="panel mb-5">
        {groups.length === 0 && <p className="text-muted">没有待确认消息</p>}
        {groups.map(g => <NoticeGroup key={g.items[0].id} g={g} onAck={onAck} />)}
      </section>
      <div className="section-head flex justify-between items-center mt-8 mb-4">
        <h2 className="text-xl font-extrabold before:content-['▍'] before:text-accent before:mr-1.5">历史消息 · {confirmedAll.length} 条</h2>
        <button className="btn text-sm" onClick={() => setShowHistory(!showHistory)}>
          {showHistory ? '收起历史 ▴' : '查看历史 ▾'}
        </button>
      </div>
      <AnimatePresence initial={false}>
        {showHistory && (
          <motion.section initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 8 }} transition={{ duration: 0.2, ease: 'easeOut' }}>
            <HistoryList confirmedAll={confirmedAll} tasks={data.tasks || []} />
          </motion.section>
        )}
      </AnimatePresence>
    </div>
  )
}

function HistoryList({ confirmedAll, tasks }) {
  const [search, setSearch] = useState('')
  const taskTitle = id => { const t = tasks.find(x => x.id === id); return t ? t.title : null }
  const groups = []
  const byKey = new Map()
  for (const n of confirmedAll) {
    // 按任务聚合：催办、老板回复都归到所属任务；无任务关联的按标题+正文兜底归组
    const key = n.task_id ? 'task:' + n.task_id : 'text:' + n.title + '::' + n.body
    if (byKey.has(key)) byKey.get(key).items.push(n)
    else { const g = { key, taskId: n.task_id || null, title: n.task_id ? (taskTitle(n.task_id) || n.title) : n.title, body: n.task_id ? '' : n.body, items: [n] }; byKey.set(key, g); groups.push(g) }
  }
  for (const g of groups) g.last = Math.max(...g.items.map(x => x.confirmed_at || x.created))
  groups.sort((a, b) => b.last - a.last)
  const q = search.toLowerCase()
  const filtered = search ? groups.filter(g => g.title.toLowerCase().includes(q) || g.items.some(x => x.title.toLowerCase().includes(q))) : groups
  const shown = filtered.slice(0, 20)
  const hidden = filtered.length - shown.length
  return (
    <section className="panel">
      <input type="search" value={search} onChange={e => setSearch(e.target.value)} placeholder="按任务或通知标题搜索历史消息"
        className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 text-sm bg-white mb-3" />
      {shown.map(g => (
        <details key={g.key} className="border-b border-line">
          <summary className="cursor-pointer flex items-center gap-2 min-h-[40px] text-ink-2 font-semibold text-[13px]">
            <span className="text-accent">▸</span>
            {g.title} · {g.items.length} 条通知 · 最近 {dt(g.last)}
          </summary>
          <div className="pl-5 py-1">
            {g.body && <p className="text-ink-2 text-[13px]">{g.body}</p>}
            {g.items.slice().sort((a, b) => b.created - a.created).map(x => (
              <div key={x.id} className="py-1.5 border-b border-line last:border-0">
                <small className="block text-muted text-xs">{dt(x.created, 'full')} · 已确认 {dt(x.confirmed_at)}</small>
                <p className="text-ink-2 text-[13px] font-semibold">{x.title}</p>
                {x.body && <p className="text-ink-2 text-[13px] whitespace-pre-wrap">{x.body}</p>}
              </div>
            ))}
          </div>
        </details>
      ))}
      {hidden > 0 && <p className="source-note mt-2">还有 {hidden} 组更早的历史（用搜索框缩小范围）</p>}
      {!filtered.length && <p className="text-muted">没有匹配的历史消息</p>}
    </section>
  )
}

function NoticeGroup({ g, onAck }) {
  const n = g.items[0]
  const unconfirmed = g.items.filter(x => x.confirmed_at === null)
  return (
    <article className="py-3 border-b border-line last:border-0">
      <div className="flex items-center gap-2">
        <small className="text-muted text-xs">{dt(n.created)} · {n.kind === 'reminder' ? '一次提醒' : '站内消息'}{g.items.length > 1 && ` · 重复 ${g.items.length} 次`}</small>
      </div>
      <h3 className="font-bold mt-1">
        {g.title}
        {g.items.length > 1 && <span className="inline-block ml-2 px-2 py-px rounded-full bg-accent-bg text-accent-ink text-[11px] font-extrabold border border-[#f3d9ae]">×{g.items.length}</span>}
      </h3>
      <p className="text-ink-2 text-[13px] mt-1">{g.body}</p>
      {unconfirmed.length === g.items.length && g.items.length > 1 ? (
        <button className="btn-primary text-sm mt-2" onClick={() => onAck.batch(unconfirmed)}>全部收到（{unconfirmed.length} 条）</button>
      ) : unconfirmed.length === 1 ? (
        <button className="btn-primary text-sm mt-2" onClick={() => onAck.one(n)}>收到</button>
      ) : (
        <span className="badge badge-green">已确认 {dt(g.items.at(-1).confirmed_at)}</span>
      )}
      {g.items.length > 1 && (
        <details className="mt-2">
          <summary className="text-accent-ink text-xs cursor-pointer">展开 {g.items.length} 条记录</summary>
          {g.items.map(x => <small key={x.id} className="block text-muted text-xs pl-3 border-l border-line-strong my-1">{dt(x.created, 'full')} · {x.confirmed_at ? '已确认 ' + dt(x.confirmed_at) : '未确认'}</small>)}
        </details>
      )}
    </article>
  )
}
