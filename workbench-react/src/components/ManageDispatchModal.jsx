import { useState } from 'react'
import { post } from '../lib/api.js'
import ModalShell, { ModalHead } from './ui/ModalShell.jsx'

// 老板调整/取消临时派单（移植原版 manageDispatch → POST /dispatches/:id/manage）
export default function ManageDispatchModal({ task, data, onClose, refresh, showToast }) {
  const [mode, setMode] = useState('adjust') // adjust | cancel
  const [reason, setReason] = useState('')
  const [urgent, setUrgent] = useState(!!task.urgent)
  const [deadline, setDeadline] = useState(task.deadline_at ? toLocalInput(task.deadline_at) : '')
  const [executor, setExecutor] = useState(String(task.employee_id || ''))
  const [busy, setBusy] = useState(false)
  const eligibleEmployees = data.employees.filter(e => e.id !== task.employee_id)

  const submit = async () => {
    if (busy) return
    setBusy(true)
    try {
      if (mode === 'cancel') {
        if (!reason.trim()) { showToast('请填写取消原因', 'error'); setBusy(false); return }
        await post('/dispatches/' + task.id + '/manage', { cancel: true, reason: reason.trim() }, data.me.id)
        onClose(); showToast('任务已取消，原记录和进度保留'); await refresh(true)
        return
      }
      const payload = { urgent, employee_id: Number(executor || task.employee_id), deadline_at: deadline || null }
      await post('/dispatches/' + task.id + '/manage', payload, data.me.id)
      onClose(); showToast('派单已更新'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }

  return (
    <ModalShell onClose={onClose} label="调整或取消派单">
      <ModalHead eyebrow="管理派单" title="调整或取消派单" onClose={onClose} />
      <p className="text-muted text-[13px] mt-2">{task.title}</p>
      <div className="grid grid-cols-2 gap-2 mt-4">
        <button onClick={() => setMode('adjust')} aria-pressed={mode === 'adjust'}
          className={'py-3 rounded-xl text-sm font-bold border transition-colors duration-200 ' + (mode === 'adjust' ? 'bg-accent-bg border-[#f3d9ae] text-accent-ink' : 'bg-surface border-line text-ink-2')}>
          调整派单
        </button>
        <button onClick={() => setMode('cancel')} aria-pressed={mode === 'cancel'}
          className={'py-3 rounded-xl text-sm font-bold border transition-colors duration-200 ' + (mode === 'cancel' ? 'bg-danger-bg border-[#f5c2bd] text-danger-ink' : 'bg-surface border-line text-ink-2')}>
          取消任务
        </button>
      </div>
      {mode === 'cancel' ? (
        <>
          <label className="block text-[13px] font-semibold text-ink-2 mt-4">取消原因（必填，会通知员工）
            <textarea value={reason} onChange={e => setReason(e.target.value)} maxLength={500}
              className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[80px] text-base bg-white" />
          </label>
          <p className="source-note mt-2">取消后任务记录和已完成进度保留，员工队列自动推进到下一项。</p>
        </>
      ) : (
        <>
          <label className="block text-[13px] font-semibold text-ink-2 mt-4">改派员工（选填）
            <select value={executor} onChange={e => setExecutor(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
              <option value={String(task.employee_id)}>保持现任执行人</option>
              {eligibleEmployees.map(e => <option key={e.id} value={e.id}>{e.name || e.username}</option>)}
            </select>
          </label>
          <label className="block text-[13px] font-semibold text-ink-2 mt-4">截止时间（选填）
            <input type="datetime-local" value={deadline} onChange={e => setDeadline(e.target.value)}
              className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
          </label>
          <label className="flex items-center gap-2 mt-4 text-sm font-semibold text-ink-2">
            <input type="checkbox" checked={urgent} onChange={e => setUrgent(e.target.checked)} className="accent-[#d97706]" />
            标记为紧急（工作时段内立即插队；夜间仍排下一工作时段开始）
          </label>
          <p className="source-note mt-2">改派后原员工收到交接通知，新员工自动接手已有进度。</p>
        </>
      )}
      <div className="flex justify-end mt-5">
        <button onClick={submit} disabled={busy} className={mode === 'cancel' ? 'btn-primary' : 'btn-primary'}>
          {busy ? '处理中…' : mode === 'cancel' ? '确认取消' : '保存调整'}
        </button>
      </div>
    </ModalShell>
  )
}

function toLocalInput(epoch) {
  const d = new Date(epoch * 1000)
  const pad = n => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}
