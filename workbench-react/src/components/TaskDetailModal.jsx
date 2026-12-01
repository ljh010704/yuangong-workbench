import { useEffect, useState } from 'react'
import { api } from '../lib/api.js'
import { names, actions, dt, duration } from '../lib/format.js'
import { Timeline } from './ui/patterns.jsx'
import ModalShell, { ModalHead } from './ui/ModalShell.jsx'
import DiscussionPanel from './DiscussionPanel.jsx'
import ManageDispatchModal from './ManageDispatchModal.jsx'

// 任务详情：完整时间线 + 图文交流 + 老板管理派单入口（移植原版 taskTimeline）
export default function TaskDetailModal({ task, data, onClose, refresh, showToast }) {
  const boss = data.me.boss
  const [full, setFull] = useState(null)
  const [error, setError] = useState('')
  const [manageOpen, setManageOpen] = useState(false)
  useEffect(() => {
    api('/ops/tasks/' + task.id)
      .then(r => setFull(r))
      .catch(e => setError(e.message))
  }, [task.id])
  const t = full?.task || task
  const events = (full?.events || []).slice().reverse() // 最早在前
  const canManage = boss && t.dispatch_group && ['queued', 'active', 'paused', 'interrupted'].includes(t.status)

  return (
    <ModalShell onClose={onClose} width={720} label="任务详情">
      <ModalHead eyebrow="任务详情" title={t.title} onClose={onClose} />
      <div className="flex items-center gap-2 flex-wrap mt-3">
        <span className={'badge ' + (t.status === 'completed' ? 'badge-green' : t.status === 'submitted' ? 'badge-orange' : t.urgent && t.status !== 'completed' ? 'badge-red' : '')}>{names[t.status]}</span>
        {t.urgent && t.status !== 'completed' && <span className="badge badge-red">紧急</span>}
        {(t.shop_ids || []).map(id => <span key={id} className="badge">{data.shops.find(s => s.id === id)?.alias || id}</span>)}
        {t.daily && <span className="badge">日常任务</span>}
      </div>
      <div className="text-[13px] text-ink-2 mt-3 space-y-1">
        {boss && <p><b>执行人：</b>{data.employees.find(e => e.id === t.employee_id)?.name || '员工'}</p>}
        <p><b>来源：</b>{t.source || '—'}</p>
        <p><b>创建：</b>{dt(t.created, 'full')} · 计划开始 {dt(t.eligible_at, 'full')}</p>
        {t.deadline_at && <p><b>截止：</b>{dt(t.deadline_at, 'full')}</p>}
        {t.active_since != null && <p><b>工作台计时：</b>{duration(t.processing_seconds)}</p>}
        {t.progress && <p><b>已知进度：</b>{t.progress}</p>}
        {t.pause_reason && <p><b>暂缓原因：</b>{t.pause_reason}</p>}
      </div>
      {(t.daily?.instructions || t.instructions) && (
        <div className="mt-4 bg-surface-2 border border-line rounded-xl p-4">
          <h3 className="font-bold text-[14px] mb-1">操作说明与交付要求</h3>
          <p className="text-ink-2 text-[14px] leading-relaxed whitespace-pre-wrap m-0">{t.daily?.instructions || t.instructions}</p>
          {t.daily?.criteria?.length > 0 && (
            <ul className="list-disc pl-5 text-[12px] text-ink-2 mt-2">{t.daily.criteria.map((c, i) => <li key={i}>{c}</li>)}</ul>
          )}
        </div>
      )}
      {canManage && (
        <div className="mt-4">
          <button className="btn text-sm" onClick={() => setManageOpen(true)}>调整或取消派单</button>
          <p className="source-note mt-1">紧急标记、截止时间、改派或取消都在这里。</p>
        </div>
      )}
      <h3 className="font-bold text-[14px] mt-5 mb-2">完整时间线</h3>
      {error && <p className="text-danger text-[13px]">{error}</p>}
      {!full && !error && <p className="text-muted text-[13px]">正在载入任务记录…</p>}
      {full && events.length === 0 && <p className="text-muted text-[13px]">暂无流转记录。</p>}
      {full && events.length > 0 && (
        <Timeline events={events} renderEntry={e => {
          let detail = {}
          try { detail = typeof e.detail === 'string' ? JSON.parse(e.detail) : (e.detail || {}) } catch (err) {}
          const state = e.before_state || e.after_state
            ? <span className="text-muted text-xs">{e.before_state ? names[e.before_state] || e.before_state : ''}{e.after_state && e.after_state !== e.before_state ? ' → ' + (names[e.after_state] || e.after_state) : ''}</span>
            : null
          return (
            <div className="pb-1">
              <p className="m-0 text-[13px]"><b>{actions[e.action] || e.action}</b>{state && <span className="ml-2">{state}</span>}</p>
              {detail.reason && <p className="m-0 text-muted text-xs mt-0.5">{detail.reason}</p>}
              {detail.kind && detail.summary && <p className="m-0 text-muted text-xs mt-0.5">{detail.kind === 'help' ? '求助' : detail.kind === 'approval' ? '审批' : detail.kind === 'aftersale' ? '紧急售后' : detail.kind}：{detail.summary}</p>}
              <p className="m-0 text-muted text-xs mt-0.5">{dt(e.created, 'full')}</p>
            </div>
          )
        }} />
      )}
      <h3 className="font-bold text-[14px] mt-6 mb-1">图文交流</h3>
      <p className="source-note mt-0">有问题或补充截图直接发在这里，双方都能看到；正式验收仍走提交流程。</p>
      <DiscussionPanel task={t} userId={data.me.id} showToast={showToast} />
      {manageOpen && <ManageDispatchModal task={t} data={data} onClose={() => setManageOpen(false)} refresh={refresh} showToast={showToast} />}
    </ModalShell>
  )
}
