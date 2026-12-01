import { useState, useEffect } from 'react'
import { AnimatePresence } from 'framer-motion'
import { api, post, saveToken } from '../lib/api.js'
import ModalShell, { ModalHead } from '../components/ui/ModalShell.jsx'

// ── 设置页：工作时段 / 账号与安全 / 休息排班 / 微信通知渠道（全部按钮接通后端） ──
export default function Settings({ data, refresh, showToast }) {
  const boss = data.me.boss
  const s = data.settings || {}
  const workdays = s.workdays || []
  const dayNames = '一二三四五六日'.split('')
  const [modal, setModal] = useState(null)
  const close = () => setModal(null)
  const open = name => setModal(name)

  return (
    <div>
      <div className="section-head flex justify-between items-center mb-4">
        <h2 className="text-xl font-extrabold before:content-['▍'] before:text-accent before:mr-1.5">工作与通知</h2>
      </div>
      {/* 工作时段 */}
      <section className="panel p-5 rounded-lg mb-5">
        <h3 className="font-bold mb-2">工作时间安排</h3>
        <p className="text-ink-2">北京时间 {(s.start_hour ?? 9) + ':00 — ' + (s.end_hour ?? 17) + ':00 · ' + (workdays.length === 7 ? '每日' : workdays.length ? workdays.map(d => '周' + dayNames[d]).join('、') : '每日')}</p>
        <p className="source-note mt-2">下班后的消息与任务自动安排到下一工作时段，不会深夜打扰；15 分钟未确认只催办一次。</p>
        <p className="source-note">紧急任务在工作时段内立即插队处理；下班后提交的（含紧急）都排到下一工作时段开始。</p>
        <p className="source-note">连续处理超过 {s.long_task_minutes ?? 90} 分钟的任务会在老板页面标记，方便安排休息，不推送到手机。</p>
        {boss && <button className="btn text-sm mt-3" onClick={() => open('work')}>调整工作时间</button>}
      </section>
      {/* 账号与安全 */}
      <section className="panel p-5 rounded-lg mb-5">
        <h3 className="font-bold mb-2">账号与安全</h3>
        <p className="text-ink-2">账号：{data.me.username}</p>
        <b className="acc-group-label block mt-4 text-[13px] font-bold text-accent-ink">我的账号</b>
        <div className="flex gap-2 flex-wrap mt-2">
          <button className="btn text-sm" onClick={() => open('password')}>修改我的密码</button>
          <button className="btn text-sm" onClick={() => open('email')}>找回邮箱</button>
        </div>
        {boss && (
          <>
            <b className="acc-group-label block mt-5 text-[13px] font-bold text-accent-ink">员工账号管理</b>
            <div className="flex gap-2 flex-wrap mt-2">
              <button className="btn text-sm" onClick={() => open('registrations')}>待确认的员工注册</button>
              <button className="btn text-sm" onClick={() => open('create')}>新增员工账号</button>
              <button className="btn text-sm" onClick={() => open('reset')}>重置员工密码</button>
              <button className="btn text-sm" onClick={() => open('mail')}>找回邮件发件箱</button>
            </div>
          </>
        )}
      </section>
      {/* 日常任务时间 */}
      {boss && data.daily_settings && (
        <section className="panel p-5 rounded-lg mb-5">
          <h3 className="font-bold mb-2">日常任务时间</h3>
          <p className="text-ink-2">时间可调整；员工正在处理的任务不会被自动跳过。</p>
          <p className="source-note mt-2">{DAILY_ITEMS.map(([k, l]) => l + ' ' + (data.daily_settings.schedule?.[k] || '—')).join(' · ')}</p>
          <p className="source-note">经营数据任务：{data.daily_settings.optional_analysis ? '已启用（数据不足可说明）' : '暂不启用'}</p>
          <button className="btn text-sm mt-3" onClick={() => open('daily')}>调整日常时间表</button>
        </section>
      )}
      {/* 休息与排班 */}
      {data.leave && <LeaveSection data={data} refresh={refresh} showToast={showToast} open={open} modal={modal} close={close} />}
      {/* 微信通知渠道 */}
      <ChannelSection data={data} refresh={refresh} showToast={showToast} boss={boss} />
      {/* 弹窗集中挂载 */}
      <AnimatePresence>
        {modal === 'work' && <WorkSettingsModal data={data} s={s} onClose={close} refresh={refresh} showToast={showToast} />}
        {modal === 'password' && <PasswordModal onClose={close} showToast={showToast} />}
        {modal === 'email' && <EmailBindModal onClose={close} showToast={showToast} />}
        {modal === 'registrations' && <RegistrationsModal onClose={close} refresh={refresh} showToast={showToast} />}
        {modal === 'create' && <CreateEmployeeModal onClose={close} refresh={refresh} showToast={showToast} />}
        {modal === 'reset' && <ResetPasswordModal data={data} onClose={close} refresh={refresh} showToast={showToast} />}
        {modal === 'mail' && <MailModal onClose={close} showToast={showToast} />}
        {modal === 'daily' && <DailyScheduleModal data={data} onClose={close} refresh={refresh} showToast={showToast} />}
        {modal === 'grant' && <GrantModal data={data} onClose={close} refresh={refresh} showToast={showToast} />}
        {modal === 'book' && <BookModal data={data} onClose={close} refresh={refresh} showToast={showToast} />}
      </AnimatePresence>
    </div>
  )
}

// ── 工作时间调整（老板） ──
function WorkSettingsModal({ data, s, onClose, refresh, showToast }) {
  const dayNames = '一二三四五六日'.split('')
  const [start, setStart] = useState(s.start_hour ?? 9)
  const [end, setEnd] = useState(s.end_hour ?? 17)
  const [days, setDays] = useState(() => new Set(s.workdays || [0, 1, 2, 3, 4, 5, 6]))
  const [longMinutes, setLongMinutes] = useState(s.long_task_minutes ?? 90)
  const [busy, setBusy] = useState(false)
  const toggleDay = d => setDays(prev => { const n = new Set(prev); n.has(d) ? n.delete(d) : n.add(d); return n })
  const submit = async () => {
    if (busy) return
    if (![...days].length) { showToast('至少选择一个工作日', 'error'); return }
    setBusy(true)
    try {
      await post('/settings', { start_hour: Number(start), end_hour: Number(end), workdays: [...days].sort(), long_task_minutes: Number(longMinutes) }, data.me.id)
      onClose(); showToast('工作时间已更新，未开始的排期会自动重排'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={560} label="调整工作时间">
      <ModalHead eyebrow="工作时间" title="调整工作时间安排" onClose={onClose} />
      <div className="grid grid-cols-2 gap-3 mt-4">
        <label className="block text-[13px] font-semibold text-ink-2">每天开始（0–23 点）
          <input type="number" min="0" max="23" value={start} onChange={e => setStart(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">每天结束（1–24 点）
          <input type="number" min="1" max="24" value={end} onChange={e => setEnd(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
        </label>
      </div>
      <h3 className="font-bold text-[14px] mt-4">工作日</h3>
      <div className="flex flex-wrap gap-2 mt-2">
        {dayNames.map((name, d) => (
          <label key={d} className={'flex items-center gap-2 px-3 py-2 rounded-xl border text-sm font-semibold cursor-pointer transition-colors duration-200 ' + (days.has(d) ? 'bg-accent-bg border-[#f3d9ae] text-accent-ink' : 'bg-surface-2 border-line text-ink-2')}>
            <input type="checkbox" checked={days.has(d)} onChange={() => toggleDay(d)} className="accent-[#d97706]" />周{name}
          </label>
        ))}
      </div>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">连续处理多久提醒休息（分钟）
        <input type="number" min="1" max="1440" value={longMinutes} onChange={e => setLongMinutes(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <p className="source-note mt-2">改动后，未开始的派单会按新时段自动重排；正在进行的任务计时不受影响。</p>
      <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '保存中…' : '保存'}</button></div>
    </ModalShell>
  )
}

// ── 修改密码（全员；成功后本机登录态作废需重新登录） ──
function PasswordModal({ onClose, showToast }) {
  const [oldPwd, setOld] = useState('')
  const [newPwd, setNew] = useState('')
  const [again, setAgain] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (busy) return
    if (!oldPwd) { showToast('请填写当前密码', 'error'); return }
    if (newPwd.length < 8) { showToast('新密码至少 8 位，建议字母加数字组合', 'error'); return }
    if (newPwd !== again) { showToast('两次输入的新密码不一致', 'error'); return }
    setBusy(true)
    try {
      await api('/user/password', 'POST', { old_password: oldPwd, new_password: newPwd })
      saveToken(null)
      showToast('密码已修改，请用新密码重新登录')
      setTimeout(() => location.reload(), 1200)
    } catch (e) { showToast(e.message, 'error'); setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={480} label="修改密码">
      <ModalHead eyebrow="账号安全" title="修改我的密码" onClose={onClose} />
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">当前密码
        <input type="password" value={oldPwd} onChange={e => setOld(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">新密码（至少 8 位）
        <input type="password" value={newPwd} onChange={e => setNew(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">再输入一次新密码
        <input type="password" value={again} onChange={e => setAgain(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <p className="source-note mt-2">修改成功后需要用新密码重新登录。</p>
      <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '提交中…' : '确认修改'}</button></div>
    </ModalShell>
  )
}

// ── 找回邮箱（全员；需当前密码复核） ──
function EmailBindModal({ onClose, showToast }) {
  const [password, setPassword] = useState('')
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (busy) return
    if (!password) { showToast('请填写当前密码复核身份', 'error'); return }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { showToast('请填写有效邮箱地址', 'error'); return }
    setBusy(true)
    try {
      await api('/accounts/email/bind', 'POST', { password, email })
      onClose(); showToast('找回邮箱已保存')
    } catch (e) { showToast(e.message, 'error'); setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={480} label="找回邮箱">
      <ModalHead eyebrow="账号安全" title="设置找回邮箱" onClose={onClose} />
      <p className="source-note mt-3">忘记密码时，重置链接发到这个邮箱；请填写本人能收信的邮箱。</p>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">当前密码（复核身份）
        <input type="password" value={password} onChange={e => setPassword(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">找回邮箱
        <input type="email" value={email} onChange={e => setEmail(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '保存中…' : '保存邮箱'}</button></div>
    </ModalShell>
  )
}

// ── 待确认的员工注册（老板） ──
function RegistrationsModal({ onClose, refresh, showToast }) {
  const [pending, setPending] = useState(null)
  const [busy, setBusy] = useState(0)
  const load = () => api('/accounts/registrations').then(r => setPending(r.pending)).catch(e => showToast(e.message, 'error'))
  useEffect(() => { load() }, [])
  const approve = async uid => {
    if (busy) return
    setBusy(uid)
    try {
      const r = await api('/accounts/approve', 'POST', { user_id: uid })
      showToast(r.message || '已确认员工账号'); await load(); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(0) }
  }
  const reject = async uid => {
    if (busy) return
    setBusy(uid)
    try {
      const r = await api('/accounts/reject', 'POST', { user_id: uid })
      showToast(r.message || '已拒绝该注册申请'); await load(); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(0) }
  }
  return (
    <ModalShell onClose={onClose} label="待确认的员工注册">
      <ModalHead eyebrow="员工账号" title="待确认的员工注册" onClose={onClose} />
      {pending === null && <p className="text-muted text-[13px] mt-4">正在载入…</p>}
      {pending?.length === 0 && <p className="text-muted text-[13px] mt-4">目前没有待确认的注册。员工在登录页自助注册后会出现在这里。</p>}
      {pending?.length > 0 && (
        <div className="mt-4 space-y-2">
          {pending.map(r => (
            <div key={r.id} className="flex items-center justify-between gap-3 bg-surface-2 border border-line rounded-xl px-4 py-3">
              <div>
                <b>{r.name || r.username}</b>
                <p className="text-muted text-xs m-0">注册名 {r.username}</p>
              </div>
              <div className="flex items-center gap-2">
                <button className="btn text-sm" disabled={busy === r.id} onClick={() => reject(r.id)}>拒绝</button>
                <button className="btn-primary text-sm" disabled={busy === r.id} onClick={() => approve(r.id)}>{busy === r.id ? '处理中…' : '确认开通'}</button>
              </div>
            </div>
          ))}
        </div>
      )}
      <p className="source-note mt-3">确认后账号即可登录；店铺分配在「售后与经营」页按店设置。</p>
    </ModalShell>
  )
}

// ── 新增员工账号（老板；需老板密码复核） ──
function CreateEmployeeModal({ onClose, refresh, showToast }) {
  const [username, setUsername] = useState('')
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [bossPwd, setBossPwd] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (busy) return
    if (!/^[A-Za-z0-9_-]{3,64}$/.test(username)) { showToast('登录名需 3～64 位字母、数字、下划线或短横线', 'error'); return }
    if (!name.trim()) { showToast('请填写员工称呼', 'error'); return }
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) { showToast('请填写有效邮箱', 'error'); return }
    if (password.length < 8) { showToast('初始密码至少 8 位', 'error'); return }
    if (!bossPwd) { showToast('请填写你的（老板）密码复核', 'error'); return }
    setBusy(true)
    try {
      const r = await api('/accounts/create', 'POST', { username, name, email, password, boss_password: bossPwd })
      showToast(r.message || '员工账号已开通'); onClose(); await refresh(true)
    } catch (e) { showToast(e.message, 'error'); setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} label="新增员工账号">
      <ModalHead eyebrow="员工账号" title="新增员工账号" onClose={onClose} />
      <div className="grid grid-cols-2 gap-3 mt-4">
        <label className="block text-[13px] font-semibold text-ink-2">登录名（字母数字下划线）
          <input value={username} onChange={e => setUsername(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">员工称呼
          <input value={name} onChange={e => setName(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
        </label>
      </div>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">员工邮箱（当前不发邮件，仅备案）
        <input type="email" value={email} onChange={e => setEmail(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">初始密码（至少 8 位）
        <input type="text" value={password} onChange={e => setPassword(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">你的（老板）登录密码（复核）
        <input type="password" value={bossPwd} onChange={e => setBossPwd(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <p className="source-note mt-2">开通后请当面或私下告知初始密码；员工首次登录后自行修改。</p>
      <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '开通中…' : '开通账号'}</button></div>
    </ModalShell>
  )
}

// ── 重置员工密码（老板；需老板密码复核） ──
function ResetPasswordModal({ data, onClose, refresh, showToast }) {
  const [uid, setUid] = useState('')
  const [password, setPassword] = useState('')
  const [bossPwd, setBossPwd] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (busy) return
    if (!uid) { showToast('请选择员工', 'error'); return }
    if (password.length < 8) { showToast('临时密码至少 8 位', 'error'); return }
    if (!bossPwd) { showToast('请填写你的（老板）密码复核', 'error'); return }
    setBusy(true)
    try {
      const r = await api('/accounts/reset', 'POST', { user_id: Number(uid), password, boss_password: bossPwd })
      showToast(r.message || '密码已重置'); onClose(); await refresh(true)
    } catch (e) { showToast(e.message, 'error'); setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} label="重置员工密码">
      <ModalHead eyebrow="员工账号" title="重置员工密码" onClose={onClose} />
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">选择员工
        <select value={uid} onChange={e => setUid(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
          <option value="">请选择</option>
          {data.employees.map(e => <option key={e.id} value={e.id}>{e.name || e.username}</option>)}
        </select>
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">临时密码（至少 8 位）
        <input type="text" value={password} onChange={e => setPassword(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">你的（老板）登录密码（复核）
        <input type="password" value={bossPwd} onChange={e => setBossPwd(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <p className="source-note mt-2">重置后该员工的工作台登录立即失效，请私下告知临时密码。</p>
      <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '重置中…' : '重置密码'}</button></div>
    </ModalShell>
  )
}

// ── 找回邮件发件箱（老板；配置即发测试邮件） ──
function MailModal({ onClose, showToast }) {
  const [state, setState] = useState(null)
  const [sender, setSender] = useState('')
  const [authorization, setAuthorization] = useState('')
  const [baseUrl, setBaseUrl] = useState(location.origin + '/workbench')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    api('/accounts/mail').then(r => { setState(r); setSender(r.sender || ''); setBaseUrl(r.base_url || (location.origin + '/workbench')) }).catch(e => showToast(e.message, 'error'))
  }, [])
  const submit = async () => {
    if (busy) return
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(sender)) { showToast('请填写发件邮箱地址', 'error'); return }
    if (!/^[A-Za-z]{16}$/.test(authorization)) { showToast('请填写 QQ 邮箱生成的 16 位授权码（不是 QQ 密码）', 'error'); return }
    setBusy(true)
    try {
      const r = await api('/accounts/mail', 'POST', { sender, authorization, base_url: baseUrl })
      showToast(r.message || '发件箱已配置'); onClose()
    } catch (e) { showToast(e.message, 'error'); setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} label="找回邮件发件箱">
      <ModalHead eyebrow="邮件服务" title="配置找回邮件发件箱" onClose={onClose} />
      {state && <p className="source-note mt-3">{state.configured ? '当前发件箱：' + (state.sender || '') + '（绑定邮箱：' + (state.bound_email || '未绑定') + '）' : '尚未配置；配置后会立即发送一封测试邮件。'}</p>}
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">发件邮箱（QQ 或 foxmail 地址）
        <input type="email" value={sender} onChange={e => setSender(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">QQ 邮箱 SMTP 授权码（16 位字母）
        <input type="text" value={authorization} onChange={e => setAuthorization(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">工作台访问地址（以 /workbench 结尾）
        <input type="url" value={baseUrl} onChange={e => setBaseUrl(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <p className="source-note mt-2">授权码在 QQ 邮箱「设置 → 账号 → POP3/SMTP 服务」生成；保存时会发一封测试邮件，请实际查收。</p>
      <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '保存中…' : '保存并发测试邮件'}</button></div>
    </ModalShell>
  )
}

// ── 休息与排班：老板设额度，员工预约/取消休息日 ──
function LeaveSection({ data, refresh, showToast, open, modal, close }) {
  const boss = data.me.boss
  const me = data.leave.employees?.find(x => x.employee_id === data.me.id)
  const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' })
  const cancel = async day => {
    try {
      await post('/leave/cancel', { day }, data.me.id)
      showToast('休息预约已取消'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') }
  }
  return (
    <section className="panel p-5 rounded-lg mb-5">
      <h3 className="font-bold mb-2">休息与排班</h3>
      {boss && data.leave.employees?.map(e => (
        <div key={e.employee_id} className="setting-row py-2.5 border-b border-line last:border-0">
          <b className="font-bold">{e.name}</b>
          <p className="text-muted text-[13px] m-0">本月可用 {e.balance.available} 天（结转 {e.balance.carry} + 本月 {e.balance.added} − 已休 {e.balance.taken} − 已约 {e.balance.reserved}）· 预约中 {e.bookings.filter(b => b.status === 'booked').length} 天</p>
        </div>
      ))}
      {boss && (
        <button className="btn text-sm mt-3" onClick={() => open('grant')}>设置员工本月休息额度</button>
      )}
      {!boss && me && (
        <>
          <p className="text-ink-2">本月可用 <b>{me.balance.available}</b> 天（结转 {me.balance.carry} + 本月 {me.balance.added} − 已休 {me.balance.taken} − 已约 {me.balance.reserved}）</p>
          {me.bookings.filter(b => b.status === 'booked').length > 0 && (
            <div className="mt-2 space-y-1">
              {me.bookings.filter(b => b.status === 'booked').map(b => (
                <p key={b.id} className="text-[13px] text-ink-2 m-0">{b.day} 已预约休息
                  <button className="text-danger-ink text-[13px] bg-transparent border-0 ml-2" onClick={() => cancel(b.day)}>取消</button>
                </p>
              ))}
            </div>
          )}
          <button className="btn text-sm mt-3" onClick={() => open('book')}>预约休息日</button>
        </>
      )}
      <p className="source-note mt-3">预约会占用额度；当天休息的任务会自动安排代班或顺延，请提前确认订单、客服和售后有人跟进。</p>
    </section>
  )
}

// ── 设置员工本月休息额度（老板） ──
function GrantModal({ data, onClose, refresh, showToast }) {
  const [uid, setUid] = useState(String(data.employees[0]?.id || ''))
  const month = new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' }).slice(0, 7)
  const [days, setDays] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (busy) return
    if (!uid) { showToast('请选择员工', 'error'); return }
    const n = Number(days)
    if (!Number.isInteger(n) || n < 0 || n > 31) { showToast('额度应为 0～31 的整数', 'error'); return }
    setBusy(true)
    try {
      const r = await post('/leave/grant', { employee_id: Number(uid), month, days: n }, data.me.id)
      onClose(); showToast(r.message || '额度已更新'); await refresh(true)
    } catch (e) { showToast(e.message, 'error'); setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={480} label="设置休息额度">
      <ModalHead eyebrow="休息排班" title={'设置 ' + month + ' 休息额度'} onClose={onClose} />
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">员工
        <select value={uid} onChange={e => setUid(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
          {data.employees.map(e => <option key={e.id} value={e.id}>{e.name || e.username}</option>)}
        </select>
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">本月可用休息天数（0～31）
        <input type="number" min="0" max="31" value={days} onChange={e => setDays(e.target.value)} placeholder="0" className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <p className="source-note mt-2">上个月没用完的额度自动结转到本月；扣除已休和已预约的天数。</p>
      <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '保存中…' : '保存额度'}</button></div>
    </ModalShell>
  )
}

// ── 员工预约休息日 ──
function BookModal({ data, onClose, refresh, showToast }) {
  const me = data.leave.employees?.find(x => x.employee_id === data.me.id)
  const [day, setDay] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (busy) return
    if (!day) { showToast('请选择休息日期', 'error'); return }
    setBusy(true)
    try {
      const r = await post('/leave/book', { day }, data.me.id)
      onClose(); showToast(r.message || '休息日已预约'); await refresh(true)
    } catch (e) { showToast(e.message, 'error'); setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={480} label="预约休息日">
      <ModalHead eyebrow="休息排班" title="预约休息日" onClose={onClose} />
      <p className="source-note mt-3">当前可用额度 {me?.balance.available ?? '—'} 天；只能预约今天及以后的日期。</p>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">休息日期
        <input type="date" value={day} min={new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Shanghai' })} onChange={e => setDay(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      <p className="source-note mt-2">预约当天休息：进行中的任务会保留进度，当天自动由同事代班或顺延。</p>
      <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '预约中…' : '确认预约'}</button></div>
    </ModalShell>
  )
}

// ── 微信通知渠道：真实状态 + 自助绑定 + 老板恢复真实发送 ──
function ChannelSection({ data, refresh, showToast, boss }) {
  const [ch, setCh] = useState(null)
  const load = () => api('/ops/notification-channel').then(setCh).catch(() => {})
  useEffect(() => { load() }, [])
  const modeText = ch ? (ch.mode === 'live' ? '真实发送已启用' : '本机模拟（不真正发送）') : ''
  return (
    <details className="more-panel mt-5">
      <summary className="cursor-pointer px-4 py-3 font-bold text-ink-2 min-h-[44px] flex items-center">微信通知渠道{ch ? ' · ' + modeText : ''}</summary>
      <div className="px-4 pb-4 text-[13px] space-y-2 text-ink-2">
        <p>服务商受理不等于手机送达或阅读；请本人核对微信，并在工作台点击收到。</p>
        {ch?.targets?.filter(t => boss ? true : t.user_id === data.me.id).map(t => (
          <div key={t.user_id} className="flex items-center justify-between gap-3 bg-surface-2 border border-line rounded-xl px-3 py-2">
            <span>{t.role}：{t.ready ? '✓ 已绑定' : '未绑定'}</span>
            {!t.ready && !boss && <BindButton data={data} showToast={showToast} onDone={() => { load(); refresh(true) }} />}
            {!t.ready && boss && <span className="text-muted text-xs">由员工本人登录后自助绑定</span>}
            {t.ready && boss && ch.mode !== 'live' && (
              <button className="btn text-xs" onClick={async () => {
                try {
                  await post('/notification-channel/resume', { verified: true, user_id: t.user_id }, data.me.id)
                  showToast('已恢复真实发送'); load(); refresh(true)
                } catch (e) { showToast(e.message, 'error') }
              }}>恢复真实发送</button>
            )}
          </div>
        ))}
        {!ch && <p>通知渠道状态载入失败，请稍后刷新重试。</p>}
        <p className="source-note m-0">近 14 天发送记录与成败统计见「自动工作日报」和老板端追踪区。</p>
      </div>
    </details>
  )
}

function BindButton({ data, showToast, onDone }) {
  const [open, setOpen] = useState(false)
  const [token, setToken] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)
  if (!open) return <button className="btn text-xs" onClick={() => setOpen(true)}>绑定我的微信</button>
  const submit = async () => {
    if (busy) return
    if (token.trim().length < 16) { showToast('请填写 PushPlus 发送码（至少 16 位）', 'error'); return }
    if (!confirm) { showToast('请先勾选已完成核对', 'error'); return }
    setBusy(true)
    try {
      const r = await post('/notification-channel/bind', { token: token.trim(), confirm: true }, data.me.id)
      showToast(r.message || '绑定完成'); setOpen(false); onDone()
    } catch (e) { showToast(e.message, 'error'); setBusy(false) }
  }
  return (
    <div className="w-full space-y-2">
      <input type="text" value={token} onChange={e => setToken(e.target.value)} placeholder="粘贴 PushPlus 发送码"
        className="w-full border border-line-strong rounded-[10px] px-3 py-2 text-base bg-white" />
      <label className="flex items-start gap-2 text-[12px] text-ink-2">
        <input type="checkbox" checked={confirm} onChange={e => setConfirm(e.target.checked)} className="mt-0.5 accent-[#d97706]" />
        已在 PushPlus 核对实名认证、当日额度与接收开关
      </label>
      <div className="flex gap-2">
        <button className="btn-primary text-xs" onClick={submit} disabled={busy}>{busy ? '绑定中…' : '确认绑定'}</button>
        <button className="btn text-xs" onClick={() => setOpen(false)}>取消</button>
      </div>
    </div>
  )
}

const fieldCls = 'w-full border border-line-strong rounded-[10px] px-3 py-2 mt-1 text-sm bg-white'

const DAILY_ITEMS = [
  ['1', '订单、客服及平台通知'], ['2', '售后巡检'], ['3', '商品异常'], ['4', '商品上架与替换'],
  ['7', '货源采购异常'], ['6', '经营数据（可选）'], ['5', '每日收尾']
]

function DailyScheduleModal({ data, onClose, refresh, showToast }) {
  const ds = data.daily_settings || {}
  const [schedule, setSchedule] = useState({ ...(ds.schedule || {}) })
  const [optional, setOptional] = useState(ds.optional_analysis ? 'true' : 'false')
  const [busy, setBusy] = useState(false)
  const send = async () => {
    setBusy(true)
    try {
      await post('/daily/settings', { schedule, optional_analysis: optional === 'true' }, data.me.id)
      await refresh(true)
      showToast('时间表已保存')
      onClose()
    } catch (e) { showToast(e.message || '保存失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={500} label="日常时间表">
      <ModalHead eyebrow="工作时间" title="调整日常任务时间" onClose={onClose} />
      <div className="grid grid-cols-2 gap-3 mt-3">
        {DAILY_ITEMS.map(([k, label]) => (
          <label key={k} className="block text-[13px] font-semibold text-ink-2">{label}
            <input type="time" value={schedule[k] || ''} onChange={e => setSchedule(v => ({ ...v, [k]: e.target.value }))} className={fieldCls} />
          </label>
        ))}
      </div>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">经营数据任务
        <select value={optional} onChange={e => setOptional(e.target.value)} className={fieldCls}>
          <option value="false">暂不启用</option>
          <option value="true">启用，数据不足可说明</option>
        </select>
      </label>
      <div className="flex justify-end mt-5">
        <button className="btn-primary text-sm" disabled={busy} onClick={send}>{busy ? '保存中…' : '保存时间表'}</button>
      </div>
    </ModalShell>
  )
}
