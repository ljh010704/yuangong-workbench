import { useEffect, useState } from 'react'
import { api, saveToken, remembered, REMEMBER_DURATION } from '../lib/api.js'
import ModalShell, { ModalHead } from '../components/ui/ModalShell.jsx'

export default function Login({ onLogin, rememberState }) {
  const rememberedLogin = remembered()
  const [username, setUsername] = useState(() => {
    try { return rememberedLogin?.username || localStorage.getItem('ops_login_username') || '' } catch (e) { return '' }
  })
  const [password, setPassword] = useState('')
  const [remember, setRemember] = useState(false)
  const [captcha, setCaptcha] = useState(null) // { id, question }
  const [captchaAnswer, setCaptchaAnswer] = useState('')
  const [error, setError] = useState(null)
  const [busy, setBusy] = useState(false)
  const [dialog, setDialog] = useState(null) // 'register' | 'forgot' | { type: 'verify' | 'reset', token }

  useEffect(() => {
    const parseHash = () => {
      const h = location.hash || ''
      const mv = h.match(/^#verify-email=([^&]+)$/)
      if (mv) {
        history.replaceState(null, '', location.pathname + location.search)
        setDialog({ type: 'verify', token: decodeURIComponent(mv[1]) })
        return
      }
      const mr = h.match(/^#reset-password=([^&]+)$/)
      if (mr) {
        history.replaceState(null, '', location.pathname + location.search)
        setDialog({ type: 'reset', token: decodeURIComponent(mr[1]) })
      }
    }
    parseHash()
    window.addEventListener('hashchange', parseHash)
    return () => window.removeEventListener('hashchange', parseHash)
  }, [])

  const submit = async e => {
    e.preventDefault()
    if (busy) return
    setBusy(true); setError(null)
    try {
      const payload = { username: username.trim(), password }
      if (captcha) {
        payload.captcha_id = captcha.id
        payload.captcha_answer = captchaAnswer.trim()
      }
      const r = await api('/login', 'POST', payload)
      saveToken(r.token, remember ? Date.now() + REMEMBER_DURATION : 0)
      try {
        if (remember) localStorage.setItem('ops_login_username', username.trim())
        else localStorage.removeItem('ops_login_username')
      } catch (err) {}
      setCaptcha(null); setCaptchaAnswer('')
      onLogin(r, remember)
    } catch (err) {
      if (err.captcha) {
        setCaptcha(err.captcha)
        setCaptchaAnswer('')
        setError(err.message || '请完成下方验证后重试')
      } else {
        setError(err.message || '登录失败')
      }
    } finally { setBusy(false) }
  }

  return (
    <div id="login-view" className="min-h-dvh grid lg:grid-cols-2 max-w-[1300px] mx-auto lg:p-[70px] px-10 py-16 lg:gap-[90px] items-center">
      <section className="login-card max-w-[420px] w-full mx-auto lg:mx-0">
        <div className="brand-mark w-[41px] h-[41px] rounded-xl grid place-items-center bg-gradient-to-br from-[#f7a828] to-[#b45309] text-white text-2xl font-extrabold shadow-[0_4px_14px_rgba(180,83,9,.4)] mb-8">秋</div>
        <span className="eyebrow">展秋运营 · 多店协同工作台</span>
        <h1 className="login-headline text-[40px] leading-[1.45] mt-4 font-extrabold tracking-tight text-ink">
          多店一心，<br /><span className="text-accent-ink">稳步增长。</span>
        </h1>
        <p className="text-muted mt-6 leading-relaxed">内部多店协同工作台——任务、选品、售后一站闭环。<br />员工专注执行，老板及时决策。</p>
        <form onSubmit={submit} className="mt-6">
          <label className="block text-[13px] font-semibold text-ink-2 mb-1">用户名
            <input value={username} onChange={e => setUsername(e.target.value)} autoComplete="username" required
              className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 text-base bg-white focus:border-accent focus:outline-2 focus:outline-accent/45" />
          </label>
          <label className="block text-[13px] font-semibold text-ink-2 mb-1 mt-4">密码
            <input type="password" value={password} onChange={e => setPassword(e.target.value)} autoComplete="current-password" required
              className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 text-base bg-white focus:border-accent focus:outline-2 focus:outline-accent/45" />
          </label>
          <label className="flex items-center gap-2 text-[13px] text-ink-2 mt-4">
            <input type="checkbox" checked={remember} onChange={e => setRemember(e.target.checked)} className="w-5 h-5" />
            在个人设备保持登录（最长约3天）
          </label>
          {captcha && (
            <label className="block text-[13px] font-semibold text-ink-2 mb-1 mt-4">
              安全验证：{captcha.question}
              <input value={captchaAnswer} onChange={e => setCaptchaAnswer(e.target.value)} inputMode="numeric" required placeholder="请输入计算结果"
                className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 text-base bg-white focus:border-accent focus:outline-2 focus:outline-accent/45" />
            </label>
          )}
          {error && <p role="alert" className="text-danger text-[13px] mt-3">{error}</p>}
          <button type="submit" disabled={busy} className="btn-primary w-full mt-5">
            {busy ? '登录中…' : '登录'}
          </button>
        </form>
        <div className="account-entry flex gap-4 items-center mt-5">
          <button type="button" onClick={() => setDialog('register')} className="text-accent-ink text-[13px] bg-transparent border-0">注册／开通账号</button>
          <button type="button" onClick={() => setDialog('forgot')} className="text-accent-ink text-[13px] bg-transparent border-0">忘记密码？</button>
        </div>
        <small className="text-muted text-xs block mt-4">内部使用，注册后需老板确认并分配店铺</small>
      </section>
      <aside className="login-aside hidden lg:flex flex-col justify-center rounded-[22px] border border-[#f3d9ae] px-12 py-20 min-h-[600px] shadow-soft"
        style={{ background: 'radial-gradient(circle at 80% 10%, #fde3bd 0%, transparent 50%), linear-gradient(150deg,#fdf1e0,#faf3e6 55%,#fdeedd)' }}>
        <span className="text-accent-deep tracking-[1.5px] text-[15px] font-bold">核心运营协同</span>
        <div className="mt-8 space-y-6">
          {['1|任务派单、计时与老板验收', '2|选品池收集、限售核验与上架登记', '3|多店售后跟踪与经营日报'].map(x => {
            const [mark, name] = x.split('|')
            return (
              <div key={mark} className="flex items-center gap-3 text-[16px] font-bold text-ink-2">
                <i className="shop-mark w-[26px] h-[26px] rounded-lg grid place-items-center not-italic text-[13px] font-extrabold text-white bg-gradient-to-br from-[#c2610a] to-[#92400e] shadow-[0_2px_6px_rgba(146,64,14,.3)]">{mark}</i>
                {name}
              </div>
            )
          })}
        </div>
      </aside>
      {dialog === 'register' && <RegisterModal onClose={() => setDialog(null)} />}
      {dialog === 'forgot' && <ForgotModal onClose={() => setDialog(null)} />}
      {dialog?.type === 'verify' && <EmailVerifyModal token={dialog.token} onClose={() => setDialog(null)} />}
      {dialog?.type === 'reset' && <EmailResetModal token={dialog.token} onClose={() => setDialog(null)} />}
    </div>
  )
}

const inputCls = 'w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-sm bg-white focus:border-accent focus:outline-2 focus:outline-accent/45'

function RegisterModal({ onClose }) {
  const [name, setName] = useState('')
  const [username, setUsername] = useState('')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [password2, setPassword2] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [done, setDone] = useState(null)
  const canSubmit = !busy && name.trim() && username.trim() && email.trim() && password
  const send = async e => {
    e.preventDefault()
    if (!canSubmit) return
    if (password !== password2) { setError('两次输入的密码不一致'); return }
    setBusy(true); setError(null)
    try {
      const r = await api('/accounts/public/register', 'POST', { name: name.trim(), username: username.trim(), email: email.trim(), password })
      setDone(r.message || '注册申请已提交')
    } catch (err) { setError(err.message || '提交失败') }
    finally { setBusy(false) }
  }
  if (done) {
    return (
      <ModalShell onClose={onClose} width={440} label="员工注册">
        <ModalHead eyebrow="员工注册" title="申请已提交" onClose={onClose} />
        <p className="text-ink-2 text-[14px] mt-4">{done}</p>
        <p className="source-note mt-2">请联系老板确认；老板确认并分配店铺后才能处理任务。邮箱需登录后验证，才能用于找回密码。</p>
        <div className="flex justify-end mt-5"><button className="btn-primary text-sm" onClick={onClose}>知道了</button></div>
      </ModalShell>
    )
  }
  return (
    <ModalShell onClose={onClose} width={440} label="员工注册">
      <ModalHead eyebrow="员工注册" title="员工自行注册" onClose={onClose} />
      <form onSubmit={send} className="mt-3">
        <label className="block text-[13px] font-semibold text-ink-2 mt-3">员工称呼
          <input value={name} onChange={e => setName(e.target.value)} className={inputCls} required />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-3">登录用户名（3～64位字母、数字、下划线或短横线）
          <input value={username} onChange={e => setUsername(e.target.value)} className={inputCls} autoComplete="username" required />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-3">邮箱
          <input type="email" value={email} onChange={e => setEmail(e.target.value)} className={inputCls} required />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-3">密码
          <input type="password" value={password} onChange={e => setPassword(e.target.value)} className={inputCls} autoComplete="new-password" required />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-3">确认密码
          <input type="password" value={password2} onChange={e => setPassword2(e.target.value)} className={inputCls} autoComplete="new-password" required />
        </label>
        <p className="source-note mt-3">提交后请联系老板确认；老板确认并分配店铺后才能处理任务。邮箱需在登录后验证，才能用于找回密码。</p>
        {error && <p role="alert" className="text-danger text-[13px] mt-2">{error}</p>}
        <div className="flex justify-end mt-4">
          <button type="submit" disabled={!canSubmit} className="btn-primary text-sm">{busy ? '提交中…' : '提交注册申请'}</button>
        </div>
      </form>
    </ModalShell>
  )
}

function ForgotModal({ onClose }) {
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [done, setDone] = useState(null)
  const send = async e => {
    e.preventDefault()
    if (busy || !email.trim()) return
    setBusy(true); setError(null)
    try {
      const r = await api('/accounts/public/forgot', 'POST', { email: email.trim() })
      setDone(r.message || '如果该邮箱已绑定账号，重置邮件已发送。')
    } catch (err) { setError(err.message || '发送失败') }
    finally { setBusy(false) }
  }
  if (done) {
    return (
      <ModalShell onClose={onClose} width={440} label="忘记密码">
        <ModalHead eyebrow="忘记密码" title="请求已提交" onClose={onClose} />
        <p className="text-ink-2 text-[14px] mt-4">{done}</p>
        <div className="flex justify-end mt-5"><button className="btn-primary text-sm" onClick={onClose}>知道了</button></div>
      </ModalShell>
    )
  }
  return (
    <ModalShell onClose={onClose} width={440} label="忘记密码">
      <ModalHead eyebrow="忘记密码" title="邮箱找回" onClose={onClose} />
      <form onSubmit={send} className="mt-3">
        <label className="block text-[13px] font-semibold text-ink-2 mt-3">已验证绑定的找回邮箱
          <input type="email" value={email} onChange={e => setEmail(e.target.value)} className={inputCls} required />
        </label>
        <p className="source-note mt-3">已开通邮件服务并验证邮箱的账号可自助找回。未绑定的员工请联系老板，通过「重置员工密码」恢复。</p>
        {error && <p role="alert" className="text-danger text-[13px] mt-2">{error}</p>}
        <div className="flex justify-end mt-4">
          <button type="submit" disabled={busy || !email.trim()} className="btn-primary text-sm">{busy ? '发送中…' : '发送密码重置邮件'}</button>
        </div>
      </form>
    </ModalShell>
  )
}

function EmailVerifyModal({ token, onClose }) {
  const [status, setStatus] = useState('loading')
  const [msg, setMsg] = useState('正在验证找回邮箱…')
  useEffect(() => {
    api('/accounts/public/verify', 'POST', { token })
      .then(r => { setStatus('ok'); setMsg(r.message || '找回邮箱已验证') })
      .catch(err => { setStatus('err'); setMsg(err.message || '验证链接无效或已过期') })
  }, [token])
  return (
    <ModalShell onClose={onClose} width={440} label="验证找回邮箱">
      <ModalHead eyebrow="邮箱验证" title={status === 'ok' ? '验证成功' : status === 'err' ? '验证失败' : '正在验证'} onClose={onClose} />
      <p className={'text-[14px] mt-4 ' + (status === 'err' ? 'text-danger' : 'text-ink-2')}>{msg}</p>
      <div className="flex justify-end mt-5"><button className="btn-primary text-sm" onClick={onClose}>返回登录</button></div>
    </ModalShell>
  )
}

function EmailResetModal({ token, onClose }) {
  const [password, setPassword] = useState('')
  const [password2, setPassword2] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [done, setDone] = useState(null)
  const send = async e => {
    e.preventDefault()
    if (busy) return
    if (password !== password2) { setError('两次输入的新密码不一致'); return }
    setBusy(true); setError(null)
    try {
      const r = await api('/accounts/public/reset', 'POST', { token, new_password: password })
      setDone(r.message || '密码已重置，请使用新密码登录。')
    } catch (err) { setError(err.message || '重置失败') }
    finally { setBusy(false) }
  }
  if (done) {
    return (
      <ModalShell onClose={onClose} width={440} label="重置密码">
        <ModalHead eyebrow="找回密码" title="密码已重置" onClose={onClose} />
        <p className="text-ink-2 text-[14px] mt-4">{done}</p>
        <div className="flex justify-end mt-5"><button className="btn-primary text-sm" onClick={onClose}>去登录</button></div>
      </ModalShell>
    )
  }
  return (
    <ModalShell onClose={onClose} width={440} label="重置密码">
      <ModalHead eyebrow="找回密码" title="设置新密码" onClose={onClose} />
      <form onSubmit={send} className="mt-3">
        <label className="block text-[13px] font-semibold text-ink-2 mt-3">新密码（至少 8 位）
          <input type="password" value={password} onChange={e => setPassword(e.target.value)} className={inputCls} autoComplete="new-password" required />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-3">确认新密码
          <input type="password" value={password2} onChange={e => setPassword2(e.target.value)} className={inputCls} autoComplete="new-password" required />
        </label>
        {error && <p role="alert" className="text-danger text-[13px] mt-2">{error}</p>}
        <div className="flex justify-end mt-4">
          <button type="submit" disabled={busy || !password} className="btn-primary text-sm">{busy ? '提交中…' : '确认重置密码'}</button>
        </div>
      </form>
    </ModalShell>
  )
}
