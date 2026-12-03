import { useEffect, useState, useCallback, useRef, lazy, Suspense } from 'react'
import { motion, AnimatePresence, MotionConfig } from 'framer-motion'
import { LayoutDashboard, CheckCircle2, Bell, ClipboardList, BarChart3, FileText, PackageSearch, Store, SlidersHorizontal, RefreshCw, LogOut, MoreHorizontal } from 'lucide-react'
import { StatusErrorPage } from './components/ErrorView.jsx'
import { api, post, saveToken, initToken, pendingList, hasToken, clearApiCache, ApiError } from './lib/api.js'
import { usePulse } from './lib/pulse.js'
import TaskDetailModal from './components/TaskDetailModal.jsx'
import ImageEvidencePicker, { EvidenceGallery } from './components/ImageEvidencePicker.jsx'
import { persistEvidence, evidenceIds } from './lib/images.js'
import Login from './views/Login.jsx'
import BossHome from './views/BossHome.jsx'
import EmployeeHome from './views/EmployeeHome.jsx'
const Messages = lazy(() => import('./views/Messages.jsx'))
const Records = lazy(() => import('./views/Records.jsx'))
const Reports = lazy(() => import('./views/Reports.jsx'))
const Applications = lazy(() => import('./views/Applications.jsx'))
const Selection = lazy(() => import('./views/Selection.jsx'))
const Business = lazy(() => import('./views/Business.jsx'))
const Settings = lazy(() => import('./views/Settings.jsx'))

// ── App 壳：登录态 + bootstrap 数据 + pulse 心跳 + 视图切换 ──
const NAV = [
  { id: 'home', label: data => (data.me.boss ? '运营首页' : '当前任务'), icon: data => (data.me.boss ? LayoutDashboard : CheckCircle2) },
  { id: 'messages', label: () => '消息与确认', icon: () => Bell },
  { id: 'records', label: () => '任务记录', icon: () => ClipboardList },
  { id: 'reports', label: () => '自动工作日报', icon: () => BarChart3 },
  { id: 'applications', label: () => '员工申请', icon: () => FileText },
  { id: 'selection', label: () => '选品库', icon: () => PackageSearch },
  { id: 'business', label: () => '售后与经营', icon: () => Store },
  { id: 'settings', label: () => '工作与通知', icon: () => SlidersHorizontal }
]

export default function App() {
  const [token, setToken] = useState(() => initToken())
  const [data, setData] = useState(() => {
    try { return initToken() ? JSON.parse(sessionStorage.getItem('ops_boot_snap_v1') || 'null') : null } catch (e) { return null }
  })
  const [view, setView] = useState(() => new URL(location.href).searchParams.get('view') || 'home')
  // 手机「分享到工作台」由原版 sw.js 落到 /workbench?share=1；分享队列的读取与保存只在原版实现，转交 /v1 处理
  useEffect(() => {
    const p = new URL(location.href).searchParams
    if (p.has('share')) location.replace('/v1?' + p.toString())
  }, [])
  const [toast, setToast] = useState(null)
  const [dispatchOpen, setDispatchOpen] = useState(false)
  const [taskOpen, setTaskOpen] = useState(null) // 任务详情弹窗
  const [moreOpen, setMoreOpen] = useState(false)
  const [netBanner, setNetBanner] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const toastTimer = useRef(null)

  const showToast = useCallback((text, kind = 'info', action = null) => {
    setToast({ text, kind, action })
    clearTimeout(toastTimer.current)
    toastTimer.current = setTimeout(() => setToast(null), kind === 'error' ? 6000 : action ? 15000 : 4200)
  }, [])

  const refresh = useCallback(async (force = false) => {
    if (!hasToken()) return
    setRefreshing(true)
    try {
      const d = await api('/ops/bootstrap')
      setData(d)
      try { sessionStorage.setItem('ops_boot_snap_v1', JSON.stringify(d)) } catch (e) {}
      setNetBanner(false)
    } catch (e) {
      if (e.status === 401) { setToken(null); setData(null) }
      else showToast(e.message, 'error')
    } finally { setRefreshing(false) }
  }, [showToast])

  // 处理邮件验证链接（已登录态打开 #verify-email=<token>）
  useEffect(() => {
    const m = location.hash.match(/^#verify-email=([^&]+)$/)
    if (!m || !token) return
    const tok = decodeURIComponent(m[1])
    history.replaceState(null, '', location.pathname + location.search)
    api('/accounts/public/verify', 'POST', { token: tok })
      .then(r => showToast(r.message || '找回邮箱已验证'))
      .catch(e => showToast(e.message || '邮箱验证失败', 'error'))
  }, [token, showToast])

  useEffect(() => {
    if (token) refresh(true)
    const onOffline = () => setNetBanner(true)
    const onOnline = () => setNetBanner(false)
    window.addEventListener('offline', onOffline)
    window.addEventListener('online', onOnline)
    if (!navigator.onLine) setNetBanner(true)
    return () => { window.removeEventListener('offline', onOffline); window.removeEventListener('online', onOnline) }
  }, [token])

  // pulse 心跳：revision 变化自动刷新（15 秒）
  usePulse({
    enabled: !!token && !!data,
    onRevision: () => refresh(true),
    onClock: () => {}
  })

  const onLogin = (loginResult, remember) => {
    setToken(loginResult.token)
    showToast('登录成功')
  }
  const logout = async () => {
    try { await api('/user/logout', 'POST', {}) } catch (e) {}
    clearApiCache()
    try { sessionStorage.removeItem('ops_boot_snap_v1') } catch (e) {}
    saveToken(null)
    setToken(null); setData(null)
  }

  // 消息确认（单条 / 批量，5 并发分批）
  const onAck = {
    one: async n => {
      try { await api('/ops/notifications/' + n.id + '/ack', 'POST', {}, 'ack-' + n.id); showToast('已确认收到'); await refresh(true) }
      catch (e) { showToast(e.message, 'error') }
    },
    batch: async list => {
      let ok = 0
      for (let i = 0; i < list.length; i += 5) {
        const batch = list.slice(i, i + 5)
        const results = await Promise.allSettled(batch.map(x => api('/ops/notifications/' + x.id + '/ack', 'POST', {}, 'ack-all-' + x.id)))
        ok += results.filter(r => r.status === 'fulfilled').length
        if (results.some(r => r.status === 'rejected')) { showToast('部分失败（已完成 ' + ok + '/' + list.length + '）', 'error'); return }
      }
      showToast('已确认全部 ' + ok + ' 条消息'); await refresh(true)
    }
  }

  // 待办卡点击 → 处理弹窗；派单按钮 → 派单弹窗
  const openRequest = r => {
    if (r.dispatch) { setDispatchOpen(true); return }
    openRequestModal(r, data, refresh, showToast)
  }

  useEffect(() => {
    const onKey = e => {
      if (e.key === 'Escape') { setMoreOpen(false); setDispatchOpen(false); setTaskOpen(null) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])
  const navigate = v => setView(v)
  useEffect(() => { window.__v2Navigate = navigate }, [])

  if (!token) return <Login onLogin={onLogin} />
  if (!data) return (
    <div className="min-h-dvh grid place-items-center bg-bg">
      <div className="text-center"><p className="font-bold">正在载入工作台…</p><p className="text-muted text-sm mt-2">已填写的内容会自动保存</p></div>
    </div>
  )

  const boss = data.me.boss
  const navDefs = NAV.map(n => ({ ...n, label: n.label(data), Icon: n.icon(data) }))
  const validView = navDefs.some(n => n.id === view)

  return (
    <MotionConfig reducedMotion="user">
    <div className="min-h-dvh flex">
      {netBanner && <div className="fixed top-0 inset-x-0 z-50 bg-warning text-white text-[13px] px-4 py-2">网络已断开；已填写的内容保存在本机，恢复后自动同步。</div>}
      {/* 侧栏：展秋运营 · 毛玻璃 + 弹簧滑动选中胶囊 + Lucide 图标 */}
      <aside className="hidden md:flex flex-col w-[232px] fixed inset-y-0 glass-sidebar px-5 py-7 z-30">
        <div className="flex items-center gap-3 px-1">
          <div className="w-[40px] h-[40px] rounded-xl grid place-items-center bg-gradient-to-br from-accent to-accent-deep text-white text-2xl font-extrabold shadow-[0_6px_18px_rgba(194,65,12,.35)]">秋</div>
          <div><b className="font-extrabold text-ink">展秋运营</b><small className="block text-xs tracking-widest text-muted mt-0.5">多店协同工作台</small></div>
        </div>
        <nav className="grid gap-1.5 mt-9">
          {navDefs.map(n => {
            const active = view === n.id
            const Icon = n.Icon
            return (
              <button key={n.id} onClick={() => setView(n.id)} aria-current={active || undefined}
                className={'relative flex items-center gap-2.5 text-left px-3.5 py-2.5 rounded-[12px] font-semibold text-[14px] transition-all duration-200 hover:translate-x-0.5 ' + (active ? 'text-accent-ink' : 'text-ink-2 hover:bg-white/60 hover:text-ink')}>
                {active && (
                  <motion.span layoutId="sidebar-active-pill"
                    transition={{ type: 'spring', stiffness: 380, damping: 30 }}
                    className="absolute inset-0 rounded-[12px] bg-gradient-to-r from-[#fef0d9] to-[#fdf4e5] border border-line-strong/80 shadow-[0_4px_14px_-4px_rgba(180,83,9,.22)]"
                    style={{ zIndex: 0 }} />
                )}
                <Icon className="w-4 h-4 relative z-10 shrink-0" />
                <span className="relative z-10">{n.label}</span>
              </button>
            )
          })}
        </nav>
        <div className="mt-auto pt-5 border-t border-line grid gap-2 px-1">
          <span className="text-sm font-semibold text-ink">{data.me.username} · {boss ? '老板' : '员工'}</span>
          <button onClick={logout} className="inline-flex items-center gap-1.5 text-left text-sm text-ink-2 hover:text-danger bg-transparent border-0 transition-colors">
            <LogOut className="w-3.5 h-3.5" />退出登录
          </button>
        </div>
      </aside>
      {/* 主区 */}
      <div className="flex-1 min-w-0 md:ml-[228px] px-4 md:px-10 py-6 md:py-8 pb-24 md:pb-8 max-w-[1700px]">
        <header className="flex justify-between items-center gap-4 mb-5">
          <div>
            <span className="eyebrow">{boss ? '老板视角 · 待办与决策' : '员工视角 · 当前任务'}</span>
            <h1 className="text-[28px] font-extrabold tracking-tight mt-1">{navDefs.find(n => n.id === view)?.label || '页面不存在'}</h1>
          </div>
          <div className="flex items-center gap-2">
            <button className="btn text-sm" onClick={() => { setView('messages') }}>
              <Bell className="w-4 h-4 text-accent-ink" />消息
              <b className="ml-0.5 px-2 py-0.5 rounded-full bg-accent-deep text-white text-xs tabular-nums">{data.notifications.filter(n => n.confirmed_at === null).length}</b>
            </button>
            <button className="btn text-sm" onClick={() => refresh(true)} disabled={refreshing}>
              <RefreshCw className={'w-4 h-4 ' + (refreshing ? 'animate-spin text-accent-ink' : '')} />刷新
            </button>
          </div>
        </header>
        <AnimatePresence initial={false}>
          <motion.main key={view} initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.15, ease: [0.22, 1, 0.36, 1] }}>
            {view === 'home' && (boss
              ? <BossHome data={data} refresh={refresh} openRequest={openRequest} showToast={showToast} />
              : <EmployeeHome data={data} refresh={refresh} showToast={showToast} />)}
            <Suspense fallback={<div className="card py-10 text-center text-sm text-muted">正在载入页面…</div>}>
            {view === 'messages' && <Messages data={data} onAck={onAck} />}
            {view === 'records' && <Records data={data} onOpenTask={task => setTaskOpen(task)} showToast={showToast} refresh={refresh} />}
            {view === 'reports' && <Reports data={data} />}
            {view === 'applications' && <Applications data={data} refresh={refresh} showToast={showToast} />}
            {view === 'selection' && <Selection data={data} refresh={refresh} showToast={showToast} />}
            {view === 'business' && <Business data={data} refresh={refresh} showToast={showToast} />}
            {view === 'settings' && <Settings data={data} refresh={refresh} showToast={showToast} />}
            {!validView && <StatusErrorPage code="404" onHome={() => setView('home')} onRetry={() => refresh(true)} />}
            </Suspense>
          </motion.main>
        </AnimatePresence>
        <footer className="text-xs text-muted mt-8 leading-relaxed">仅同步工作台任务状态，不监控抖店或拍单软件中的真实点击。任务数量不代表经营收益。</footer>
      </div>
      {/* 手机底部导航：常用三项随角色变化，全部视图经「更多」面板可达 */}
      <nav className="md:hidden fixed bottom-0 inset-x-0 z-40 flex justify-around gap-1 px-2 pt-1.5 pb-[max(10px,env(safe-area-inset-bottom))] glass-bottom-nav">
        {navDefs.filter(n => ['home', 'messages', boss ? 'business' : 'selection'].includes(n.id)).map(n => {
          const Icon = n.Icon
          return (
            <button key={n.id} onClick={() => setView(n.id)} className={'flex-1 py-1.5 text-[11px] rounded-xl min-h-[48px] flex flex-col items-center justify-center gap-0.5 transition-colors ' + (view === n.id ? 'bg-accent-bg text-accent-ink font-bold' : 'text-muted')}>
              <Icon className="w-4 h-4" />
              <span>{n.label}</span>
            </button>
          )
        })}
        <button onClick={() => setMoreOpen(true)} className={'flex-1 py-1.5 text-[11px] rounded-xl min-h-[48px] flex flex-col items-center justify-center gap-0.5 transition-colors ' + (moreOpen || !['home', 'messages', 'business', 'selection'].includes(view) ? 'bg-accent-bg text-accent-ink font-bold' : 'text-muted')}>
          <MoreHorizontal className="w-4 h-4" />
          <span>更多</span>
        </button>
      </nav>
      <AnimatePresence>
        {moreOpen && (
          <motion.div className="fixed inset-0 z-50 md:hidden" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }}
            initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setMoreOpen(false)}>
            <motion.div onClick={e => e.stopPropagation()} initial={{ y: 60, opacity: 0 }} animate={{ y: 0, opacity: 1 }} exit={{ y: 60, opacity: 0 }} transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
              className="absolute bottom-0 inset-x-0 bg-surface rounded-t-[22px] p-5 pb-10 shadow-[0_-12px_40px_rgba(93,64,28,.18)]">
              <div className="flex items-center justify-between mb-3">
                <b className="font-extrabold">全部页面</b>
                <button onClick={() => setMoreOpen(false)} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
              </div>
              <div className="grid grid-cols-3 gap-3">
                {navDefs.map(n => (
                  <button key={n.id} onClick={() => { setView(n.id); setMoreOpen(false) }}
                    className={'py-3 rounded-xl text-[13px] font-semibold border transition-colors duration-200 ' + (view === n.id ? 'bg-accent-bg border-line-strong text-accent-ink' : 'bg-surface-2 border-line text-ink-2')}>
                    {n.label}
                  </button>
                ))}
              </div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
      {/* toast */}
      <AnimatePresence>
        {toast && (
          <motion.div role="status" initial={{ opacity: 0, y: 24 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 12 }}
            className={'fixed bottom-6 left-1/2 -translate-x-1/2 z-50 flex items-center gap-3 rounded-xl px-5 py-3 max-w-[92vw] text-white ' + (toast.kind === 'error' ? 'bg-[#7a2233]' : 'bg-[#2e2925]')}
            style={{ boxShadow: '0 1px 2px rgba(0,0,0,.15), 0 14px 44px rgba(0,0,0,.28)' }}>
            <span>{toast.text}</span>
            {toast.action && (
              <button onClick={() => { const run = toast.action.run; setToast(null); run() }}
                className="font-bold text-[#fbbf24] text-sm bg-transparent border-0 underline underline-offset-4">{toast.action.label}</button>
            )}
            <button onClick={() => setToast(null)} className="text-white/80 text-sm bg-transparent border-0">关闭</button>
          </motion.div>
        )}
      </AnimatePresence>
      {/* 请求处理弹窗 */}
      <RequestModalHost />
      {/* 派发临时任务弹窗（老板） */}
      <AnimatePresence>
        {dispatchOpen && <DispatchModal data={data} onClose={() => setDispatchOpen(false)} refresh={refresh} showToast={showToast} />}
      </AnimatePresence>
      {/* 任务详情弹窗（任务记录页点击卡片） */}
      <AnimatePresence>
        {taskOpen && <TaskDetailModal task={taskOpen} data={data} onClose={() => setTaskOpen(null)} refresh={refresh} showToast={showToast} />}
      </AnimatePresence>
    </div>
    </MotionConfig>
  )
}

// ── 请求处理弹窗：完成/审批类给 approve·reject 双选，求助/售后类回复处理意见 ──
let requestModalBus = null
export function openRequestModal(r, data, refresh, showToast) {
  if (requestModalBus) requestModalBus(r, data, refresh, showToast)
}
function RequestModalHost() {
  const [state, setState] = useState(null)
  const [decision, setDecision] = useState('reply')
  const [note, setNote] = useState('')
  const [finalPrice, setFinalPrice] = useState('')
  const [presaleAction, setPresaleAction] = useState('keep')
  const [riskChecked, setRiskChecked] = useState(false)
  const [deleteConfirmed, setDeleteConfirmed] = useState(false)
  const [entries, setEntries] = useState([]) // 回复附件截图
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    requestModalBus = (r, data, refresh, showToast) => setState({ r, data, refresh, showToast })
    return () => { requestModalBus = null }
  }, [])
  useEffect(() => {
    if (!state) return
    const binary = state.r.kind === 'completion' || state.r.kind === 'approval'
    setDecision(binary ? 'approve' : 'reply')
    setNote(''); setFinalPrice(''); setPresaleAction('keep'); setRiskChecked(false); setDeleteConfirmed(false); setEntries([])
  }, [state])
  const close = () => setState(null)
  useEffect(() => {
    if (!state) return
    const onKey = e => { if (e.key === 'Escape') setState(null) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [state])
  if (!state) return null
  const { r, data, refresh, showToast } = state
  const task = data.tasks.find(t => t.id === r.task_id)
  const binary = r.kind === 'completion' || r.kind === 'approval'
  const isV4 = !!r.detail?.v4_exception
  const detailRows = []
  if (r.kind === 'approval' && !isV4) {
    detailRows.push(['商品', r.detail.product_name], ['SKU', r.detail.sku], ['关联订单', r.detail.order_ref || '未提供'])
    for (const [k, label] of [['sale_price', '当前售价'], ['purchase_cost', '采购成本'], ['platform_fee', '平台费用'], ['fulfillment_cost', '仓配/物流'], ['advertising_cost', '广告分摊']])
      detailRows.push([label, r.detail.costs?.[k] == null ? '未核实' : '¥ ' + r.detail.costs[k]])
    if (r.detail.employee_advice) detailRows.push(['员工建议', r.detail.employee_advice])
  } else if (r.detail?.result && typeof r.detail.result === 'object') {
    const res = r.detail.result
    if (res.note) detailRows.push(['提交内容', res.note])
    if (res.total_listed !== undefined) detailRows.push(['上/下架', '上架 ' + (res.total_listed ?? '待核验') + ' · 下架 ' + (res.total_delisted ?? 0)])
    for (const row of res.shops || []) {
      const s = data.shops.find(x => x.id === row.shop_id)
      detailRows.push([s?.alias || '店铺', row.checked ? '已检查' : ('上架 ' + (row.listed ?? '待核验') + ' · 下架 ' + row.delisted + (row.reason ? ' · ' + row.reason : ''))])
    }
  } else if (r.detail?.description) detailRows.push(['情况说明', r.detail.description])
  else if (typeof r.detail?.result === 'string') detailRows.push(['提交内容', r.detail.result])
  const evidenceTaskId = r.detail?.evidence_task_id || r.task_id
  const submit = async () => {
    if (busy) return
    setBusy(true)
    try {
      const full = await api('/ops/requests/' + r.id)
      const persisted = await persistEvidence(entries, evidenceTaskId, data.me.id)
      const payload = {
        decision: binary ? decision : 'reply', note,
        view_token: full.view_token, reply_evidence_ids: evidenceIds(persisted)
      }
      if (isV4 && r.kind === 'approval') {
        if (r.detail.exception_kind !== 'presale') {
          if (finalPrice === '') throw new Error('请填写老板最终决定售价')
          payload.final_price = finalPrice
        } else {
          payload.presale_action = presaleAction
          payload.risk_checked = riskChecked
          payload.delete_confirmed = deleteConfirmed
          if (presaleAction === 'delete' && !deleteConfirmed) throw new Error('请再次确认删除该商品')
        }
      }
      await post('/requests/' + r.id + '/reply', payload, data.me.id)
      close(); showToast(binary && decision === 'approve' ? '已验收通过' : binary ? '已退回' : '已回复员工'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }
  return (
    <div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }} onClick={close}>
      <motion.div onClick={e => e.stopPropagation()} initial={{ opacity: 0, y: 24, scale: 0.97 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 12 }}
        transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
        className="bg-surface rounded-[22px] p-6 w-full max-w-[650px] max-h-[85dvh] overflow-auto shadow-[0_30px_80px_rgba(93,64,28,.22)]">
        <div className="flex items-start justify-between">
          <div>
            <span className="eyebrow">处理员工提交事项 · {{ completion: '完成验收', approval: '商品审批', help: '员工求助', aftersale: '紧急售后' }[r.kind] || r.kind}</span>
            <h2 className="text-xl font-extrabold mt-1">{r.summary}</h2>
          </div>
          <button onClick={close} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
        </div>
        <p className="text-muted text-[13px] mt-2">{task ? task.shop_ids.map(id => data.shops.find(s => s.id === id)?.alias).filter(Boolean).join(' / ') : ''} · 提交人 {data.employees.find(e => e.id === r.employee_id)?.name || data.employees.find(e => e.id === r.employee_id)?.username || '员工'}</p>
        {detailRows.length > 0 && (
          <div className="mt-4 bg-surface-2 border border-line rounded-xl p-4 text-[13px] space-y-1.5">
            {detailRows.map(([k, v], idx) => <p key={k + "-" + idx}><b className="text-ink-2">{k}：</b><span className="text-ink">{v}</span></p>)}
          </div>
        )}
        {/* 员工随提交附带的截图证据（求助在顶层，日常提交在 result 内） */}
        {(r.detail?.evidence_ids?.length > 0 || r.detail?.result?.evidence_ids?.length > 0) && (
          <div className="mt-3">
            <h3 className="font-bold text-[13px] text-ink-2">员工提交的截图</h3>
            <EvidenceGallery taskId={evidenceTaskId} ids={r.detail?.evidence_ids || r.detail?.result?.evidence_ids} />
          </div>
        )}
        {/* 完成验收 / 商品审批：approve·reject 双选 */}
        {binary && (
          <div className="grid grid-cols-2 gap-2 mt-4">
            <button onClick={() => setDecision('approve')} aria-pressed={decision === 'approve'}
              className={'py-3 rounded-xl text-sm font-bold border transition-colors duration-200 ' + (decision === 'approve' ? 'bg-success-bg border-[#bfe3d0] text-success' : 'bg-surface border-line text-ink-2')}>
              ✓ {r.kind === 'completion' ? '验收通过' : '同意员工申请'}
            </button>
            <button onClick={() => setDecision('reject')} aria-pressed={decision === 'reject'}
              className={'py-3 rounded-xl text-sm font-bold border transition-colors duration-200 ' + (decision === 'reject' ? 'bg-danger-bg border-[#f5c2bd] text-danger-ink' : 'bg-surface border-line text-ink-2')}>
              ↩ {r.kind === 'completion' ? '退回补交' : '拒绝本次申请'}
            </button>
          </div>
        )}
        {/* v4 商品异常：老板决定字段 */}
        {isV4 && r.kind === 'approval' && r.detail.exception_kind !== 'presale' && (
          <label className="block text-[13px] font-semibold text-ink-2 mt-4">老板最终决定售价（员工建议 {r.detail.suggested_price ?? '未提供'}）
            <input type="number" step="0.01" min="0" value={finalPrice} onChange={e => setFinalPrice(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
          </label>
        )}
        {isV4 && r.kind === 'approval' && r.detail.exception_kind === 'presale' && (
          <div className="mt-4 space-y-2">
            <label className="block text-[13px] font-semibold text-ink-2">预售商品处理
              <select value={presaleAction} onChange={e => setPresaleAction(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
                <option value="keep">保留</option><option value="delist">下架</option><option value="delete">删除</option>
              </select>
            </label>
            <label className="flex items-center gap-2 text-[13px] text-ink-2"><input type="checkbox" checked={riskChecked} onChange={e => setRiskChecked(e.target.checked)} />已人工核实未履约订单等风险</label>
            <label className="flex items-center gap-2 text-[13px] text-ink-2"><input type="checkbox" checked={deleteConfirmed} onChange={e => setDeleteConfirmed(e.target.checked)} />再次确认删除该商品</label>
          </div>
        )}
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">处理意见（必填）
          <textarea value={note} onChange={e => setNote(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[95px] text-base bg-white" />
        </label>
        <ImageEvidencePicker entries={entries} onChange={setEntries} taskId={evidenceTaskId} label="回复附件截图（选填）" hint="随处理意见一并发给员工的截图；最多4张，总计2MB。" />
        <p className="source-note mt-2">{binary
          ? (decision === 'approve' ? '通过后员工会在消息中收到通知。' : '退回会附上你的处理意见，员工补交后重新出现在这里。')
          : '意见会以站内消息发给员工，员工确认后继续任务。'}</p>
        <div className="flex justify-end gap-2 mt-5">
          <button onClick={submit} disabled={busy || !note.trim()} className="btn-primary">{busy ? '提交中…' : '保存并通知员工'}</button>
        </div>
      </motion.div>
    </div>
  )
}

// ── 派发临时任务弹窗（老板）：说明/要求/截止/派给谁/店铺/优先级 ──
function DispatchModal({ data, onClose, refresh, showToast }) {
  const [title, setTitle] = useState('')
  const [instructions, setInstructions] = useState('')
  const [deadline, setDeadline] = useState('')
  const [empIds, setEmpIds] = useState(() => new Set())
  const [shopIds, setShopIds] = useState(() => new Set())
  const [urgent, setUrgent] = useState(false)
  const [busy, setBusy] = useState(false)
  const toggle = (setter, id) => setter(prev => { const n = new Set(prev); n.has(id) ? n.delete(id) : n.add(id); return n })
  const submit = async () => {
    if (busy) return
    if (!title.trim()) { showToast('请填写「任务说明」（必填）', 'error'); return }
    const emp = [...empIds]
    if (!emp.length) { showToast('请在「派给谁」中至少勾选一名员工', 'error'); return }
    setBusy(true)
    try {
      await post('/dispatches', { title: title.trim(), instructions, deadline_at: deadline || null, employee_ids: emp, shop_ids: [...shopIds], urgent }, data.me.id)
      onClose(); showToast(urgent ? '已派发紧急任务' : '已派发任务；多人派发会为每人生成独立任务'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }
  return (
    <motion.div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
      <motion.div onClick={e => e.stopPropagation()} initial={{ y: 24, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 12, opacity: 0 }} transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
        className="bg-surface rounded-[22px] p-6 w-full max-w-[650px] max-h-[85dvh] overflow-auto shadow-[0_30px_80px_rgba(93,64,28,.22)]">
        <div className="flex items-start justify-between">
          <div><span className="eyebrow">安排下一步</span><h2 className="text-xl font-extrabold mt-1">给员工派发任务</h2></div>
          <button onClick={onClose} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
        </div>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">任务说明（必填）
          <input value={title} onChange={e => setTitle(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">交付要求（选填）
          <textarea value={instructions} onChange={e => setInstructions(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[80px] text-base bg-white" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">截止时间（选填）
          <input type="datetime-local" value={deadline} onChange={e => setDeadline(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
        </label>
        <h3 className="font-bold text-[14px] mt-4">派给谁（必选 · 至少勾选一名员工）</h3>
        <div className="flex flex-wrap gap-2 mt-2">
          {data.employees.map(e => (
            <label key={e.id} className={'flex items-center gap-2 px-3 py-2 rounded-xl border text-sm font-semibold cursor-pointer transition-colors duration-200 ' + (empIds.has(e.id) ? 'bg-accent-bg border-line-strong text-accent-ink' : 'bg-surface-2 border-line text-ink-2')}>
              <input type="checkbox" checked={empIds.has(e.id)} onChange={() => toggle(setEmpIds, e.id)} className="accent-[#d97706]" />{e.name || e.username}
            </label>
          ))}
        </div>
        <h3 className="font-bold text-[14px] mt-4">涉及店铺（可不选 · 店铺按各人的权限分配）</h3>
        <div className="flex flex-wrap gap-2 mt-2">
          {data.shops.map(s => (
            <label key={s.id} className={'flex items-center gap-2 px-3 py-2 rounded-xl border text-sm font-semibold cursor-pointer transition-colors duration-200 ' + (shopIds.has(s.id) ? 'bg-accent-bg border-line-strong text-accent-ink' : 'bg-surface-2 border-line text-ink-2')}>
              <input type="checkbox" checked={shopIds.has(s.id)} onChange={() => toggle(setShopIds, s.id)} className="accent-[#d97706]" />{s.alias} {s.name}
            </label>
          ))}
        </div>
        <label className="flex items-center gap-2 mt-4 text-sm font-semibold text-ink-2">
          <input type="checkbox" checked={urgent} onChange={e => setUrgent(e.target.checked)} className="accent-[#d97706]" />
          紧急 · 工作时段内立即插队执行（重要订单与售后不会被强行打断）
        </label>
        <p className="source-note mt-3">下班后提交的任务（含紧急）都会排到员工下一工作时段开始，不会深夜打扰；员工休班时同样顺延。</p>
        <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '派发中…' : '派发任务'}</button></div>
      </motion.div>
    </motion.div>
  )
}
