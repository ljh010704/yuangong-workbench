import { useState, useEffect } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { cash, dt, caseStateNames } from '../lib/format.js'
import { api, post } from '../lib/api.js'
import { BorderBeam, RollingNumber, SpotlightCard, Timeline } from '../components/ui/patterns.jsx'
import ImageEvidencePicker from '../components/ImageEvidencePicker.jsx'
import ModalShell, { ModalHead } from '../components/ui/ModalShell.jsx'
import { persistEvidence, evidenceIds } from '../lib/images.js'

// ── 售后与经营：KPI 峰（可点击筛选） + 逐店表格 + 案件卡（含逾期） + 建案弹窗 ──
export default function Business({ data, refresh, showToast }) {
  const boss = data.me.boss
  const b = data.business
  const [createOpen, setCreateOpen] = useState(false)
  const [caseFilter, setCaseFilter] = useState(null) // 'open' | 'overdue' | null
  const [checkFilter, setCheckFilter] = useState(false) // 逐店表只看今日待检查
  const [caseOps, setCaseOps] = useState(null)
  if (!b) return <div className="empty py-10 text-center border border-dashed border-line-strong rounded-2xl text-muted">当前版本未启用经营模块</div>

  const openCases = b.cases.filter(c => c.status !== 'closed')
  const overdueCases = openCases.filter(c => c.deadline_at && c.deadline_at < data.server_time)
  const pendingChecks = b.summary.shops.reduce((a, s) => a + s.checks.filter(c => !c.checked_at).length, 0)
  const shopOk = sid => data.business.shops.some(x => x.id === sid && x.employee_id === data.me.id)
  const canSee = c => boss || c.owner_id === data.me.id || shopOk(c.shop_id)
  const visibleCases = b.cases.filter(canSee).slice().sort((a, z) => {
    const ao = a.status !== 'closed' && a.deadline_at && a.deadline_at < data.server_time ? 1 : 0
    const zo = z.status !== 'closed' && z.deadline_at && z.deadline_at < data.server_time ? 1 : 0
    return zo - ao || (a.deadline_at || 0) - (z.deadline_at || 0)
  }).filter(c => caseFilter === 'open' ? c.status !== 'closed' : caseFilter === 'overdue' ? (c.status !== 'closed' && c.deadline_at && c.deadline_at < data.server_time) : true)
  const shownShops = checkFilter ? b.summary.shops.filter(s => s.checks.some(c => !c.checked_at)) : b.summary.shops

  const kpis = [
    { label: '未结售后案件', num: openCases.length, danger: openCases.length > 0, active: caseFilter === 'open', toggle: () => setCaseFilter(caseFilter === 'open' ? null : 'open'), hint: '点击筛选未结案件' },
    { label: '今日待检查', num: pendingChecks, danger: pendingChecks > 0, active: checkFilter, toggle: () => setCheckFilter(!checkFilter), hint: '点击在逐店表中只看待检查' },
    { label: '已逾期案件', num: overdueCases.length, danger: overdueCases.length > 0, active: caseFilter === 'overdue', toggle: () => setCaseFilter(caseFilter === 'overdue' ? null : 'overdue'), hint: '点击筛选逾期案件' },
    { label: '在售商品登记', num: b.shops.filter(s => s.inventory_count !== null).length + ' / ' + b.shops.length, danger: false }
  ]

  return (
    <div>
      <div className="section-head flex justify-between items-center mb-4">
        <h2 className="text-xl font-extrabold before:content-['▍'] before:text-accent before:mr-1.5">逐店售后与经营</h2>
        <button className="btn-primary" onClick={() => setCreateOpen(true)}>新建售后案件</button>
      </div>
      <div className="env-chips flex gap-2 flex-wrap mb-4">
        <span className="badge">{b.automation}</span>
        <span className="badge">{b.data_source}</span>
      </div>
      {/* KPI 峰：前三项可点击筛选 */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
        {kpis.map((k, i) => (
          <div key={k.label} style={k.danger ? { borderLeft: '4px solid var(--danger)' } : null}>
            <SpotlightCard className={k.active ? 'ring-2 ring-accent bg-accent-bg' : k.danger ? 'bg-gradient-to-br from-[#fff0ef] to-white border-danger/40' : ''}>
              <button type="button" disabled={!k.toggle} onClick={k.toggle} aria-pressed={k.active || undefined}
                className="text-left bg-transparent border-0 p-0 w-full cursor-pointer disabled:cursor-default">
                <small className="text-xs font-bold" style={{ color: k.danger ? '#b42318' : 'var(--muted)' }}>
                  {k.label}{k.hint && (k.active ? ' · 已筛选 ✕' : ' · 筛选 ›')}
                </small>
                {typeof k.num === 'number'
                  ? <RollingNumber value={k.num} className="block font-extrabold tracking-tight" />
                  : <strong className="block font-extrabold tabular-nums tracking-tight text-ink">{k.num}</strong>}
              </button>
            </SpotlightCard>
          </div>
        ))}
      </div>
      {(caseFilter || checkFilter) && (
        <p className="note bg-accent-bg border border-[#f3d9ae] rounded-xl p-3 text-[13px] text-accent-deep mb-3">
          {caseFilter === 'open' && '当前只显示未结案件；'}{caseFilter === 'overdue' && '当前只显示已逾期案件；'}{checkFilter && '逐店表只显示今日还有待检查的店铺；'}
          <button className="bg-transparent border-0 text-accent-ink font-bold" onClick={() => { setCaseFilter(null); setCheckFilter(false) }}>清除筛选</button>
        </p>
      )}
      {/* 逐店状态一览 */}
      <section className="panel p-5 rounded-lg mb-5">
        <h3 className="font-bold mb-3">逐店状态一览</h3>
        <div className="overflow-auto">
          <table className="w-full text-[13px] min-w-[600px]">
            <thead><tr className="text-left text-muted border-b border-line-strong">
              <th className="py-2 pr-4 font-semibold">店铺</th><th className="py-2 pr-4 font-semibold">负责人</th><th className="py-2 pr-4 font-semibold">未结案件</th><th className="py-2 pr-4 font-semibold">今日检查</th><th className="py-2 pr-4 font-semibold">登记损失</th>
            </tr></thead>
            <tbody>
              {shownShops.map(s => (
                <tr key={s.shop_id} className={'border-b border-line last:border-0 ' + (s.open_cases > 0 ? 'bg-[#fff8f4]' : '')}>
                  <td className="py-2.5 pr-4 font-bold" style={s.open_cases > 0 ? { boxShadow: 'inset 3px 0 0 var(--accent)' } : null}>{(s.alias || '')} {s.name || ''}</td>
                  <td className="py-2.5 pr-4">{b.shops.find(x => x.id === s.shop_id)?.employee_id ? personName(s.shop_id, b, data) : '未分配'}</td>
                  <td className="py-2.5 pr-4">{s.open_cases > 0 ? <span className="badge badge-red">{s.open_cases}</span> : '0'}</td>
                  <td className="py-2.5 pr-4">{s.checks.filter(c => c.checked_at).length + ' / ' + s.checks.length || <span className="text-muted">未到时段</span>}</td>
                  <td className="py-2.5">{cash(s.recorded_loss_cents)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {checkFilter && shownShops.length === 0 && <p className="text-muted text-[13px] mt-2">今日所有检查都已完成。</p>}
        <p className="source-note mt-2">异常行 = 有未结案件；「未到时段」表示当天检查任务尚未生成或店铺已停用。</p>
      </section>
      {/* 今日逐店售后检查 */}
      {(b.checks || []).some(c => !c.checked_at) && (
        <section className="panel p-5 rounded-lg mb-5">
          <h3 className="font-bold mb-2">今日待完成的售后检查</h3>
          <p className="source-note mb-2">先进入本店抖店后台售后入口，核实待处理申请及平台显示的截止时间。系统没有自动读取平台。</p>
          {(b.checks || []).filter(c => !c.checked_at).map(ch => (
            <CheckRow key={ch.id || (ch.task_id + ch.slot)} ch={ch} b={b} data={data} refresh={refresh} showToast={showToast} />
          ))}
        </section>
      )}
      {/* 案件卡 */}
      <section className="panel p-5 rounded-lg mb-5">
        <h3 className="font-bold mb-3">独立售后案件 · 等待不算结案</h3>
        {visibleCases.length === 0 && <div className="empty py-8 text-center border border-dashed border-line-strong rounded-2xl text-muted">尚无案件；平台数据需人工核实</div>}
        {visibleCases.map(c => <CaseCard key={c.id} c={c} b={b} data={data} boss={boss} setOps={setCaseOps} />)}
      </section>
      {boss && <ShopAdmin b={b} data={data} refresh={refresh} showToast={showToast} />}
      {boss && <OrdersAdmin data={data} refresh={refresh} showToast={showToast} />}
      <ProductsAdmin b={b} data={data} refresh={refresh} showToast={showToast} />
      {/* 建案弹窗 */}
      <AnimatePresence>
        {createOpen && <CreateCaseModal data={data} onClose={() => setCreateOpen(false)} refresh={refresh} showToast={showToast} />}
        {caseOps && <CaseOpsModal caseId={caseOps} data={data} onClose={() => setCaseOps(null)} refresh={refresh} showToast={showToast} />}
      </AnimatePresence>
    </div>
  )
}

function personName(shopId, b, data) {
  const shop = b.shops.find(x => x.id === shopId)
  if (!shop) return '未分配'
  const emp = data.employees.find(e => e.id === shop.employee_id)
  return emp?.name || emp?.username || '未分配'
}

function CaseCard({ c, b, data, boss, setOps }) {
  const [open, setOpen] = useState(false)
  const overdueDays = c.status !== 'closed' && c.deadline_at ? Math.max(0, Math.floor((data.server_time - c.deadline_at) / 86400)) : 0
  const overdue = overdueDays > 0 && c.status !== 'closed'
  return (
    <BorderBeam className={'message py-3 my-2 ' + (overdue ? 'border-l-4 border-danger bg-gradient-to-r from-[#fff5f4] to-white' : 'border border-line')}>
      {overdue && (
        <div className="absolute inset-0 pointer-events-none"
          style={{ background: 'conic-gradient(from 0deg, transparent 0deg, rgba(217,45,32,.15) 40deg, transparent 90deg, transparent 270deg, rgba(217,45,32,.15) 310deg, transparent 360deg)', animation: 'beamSpin 6s linear infinite' }} />
      )}
      <div className="relative flex items-center gap-2 flex-wrap">
        {overdue && <span className="badge badge-red">已逾期 {overdueDays} 天</span>}
        <span className={'badge ' + (c.status === 'closed' ? 'badge-green' : 'badge-orange')}>{caseStateNames[c.status]}</span>
        <h3 className="font-bold">{(b.shops.find(s => s.id === c.shop_id)?.alias || '') + '店 · 单号尾号 ' + String(c.application_ref || '').slice(-4)}</h3>
      </div>
      <p className="text-ink-2 text-[13px] mt-1">{c.next_action}</p>
      <small className="text-muted text-xs">截止 {dt(c.deadline_at)} / 复查 {dt(c.next_check_at)}</small>
      <div className="mt-2 flex gap-4 items-center flex-wrap">
        <button className="text-accent-ink text-[13px] bg-transparent border-0" onClick={() => setOpen(!open)}>{boss ? '查看案件与实际记录' : '查看下一步及记录'}</button>
        {c.status !== 'closed' && (boss || c.owner_id === data.me.id) && (
          <button className="btn-primary text-xs" onClick={() => setOps(c.id)}>处理案件</button>
        )}
      </div>
      <AnimatePresence>
        {open && (
          <motion.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 6 }} transition={{ duration: 0.18 }}
            className="mt-3 bg-surface-2 border border-line rounded-xl p-4 text-[13px] space-y-2">
            <p><b>下一步：</b>{c.next_action}</p>
            {c.facts?.initial_progress && <p><b>已处理：</b>{c.facts.initial_progress}</p>}
            {(c.steps || []).map(s => <p key={s.position}><b>{s.status === 'done' ? '✓' : '○'} 步骤 {s.position}：</b>{s.instruction}{s.completed_at ? ' · ' + dt(s.completed_at) : ''}</p>)}
            {(c.events || []).slice(0, 6).map(e => <p key={e.created} className="text-muted text-xs">{dt(e.created)} · {e.action}</p>)}
            <p className="source-note">等待不算结案；老板验收前案件保持未结。</p>
          </motion.div>
        )}
      </AnimatePresence>
    </BorderBeam>
  )
}

function CreateCaseModal({ data, onClose, refresh, showToast }) {
  const shops = data.me.boss ? data.business.shops : data.business.shops.filter(s => s.employee_id === data.me.id)
  const [shop, setShop] = useState(shops[0]?.id || '')
  const [order, setOrder] = useState('')
  const [application, setApplication] = useState('')
  const [kind, setKind] = useState('仅退款')
  const [scenario, setScenario] = useState('')
  const [wait, setWait] = useState('')
  const [nextCheck, setNextCheck] = useState('')
  const [qty, setQty] = useState(1)
  const [deadline, setDeadline] = useState('')
  const [progress, setProgress] = useState('')
  const [nextStep, setNextStep] = useState('')
  const [entries, setEntries] = useState([])
  const [busy, setBusy] = useState(false)
  const scenarios = [
    ['before_warehouse', '还没发出/刚申请（仅退款或拦截前）'],
    ['in_transit', '在途：拦截或退回中'],
    ['at_warehouse', '退货已到中转仓流程'],
    ['received', '我们已收到退货'],
    ['delivered_after_failed_intercept', '拦截失败且可能已妥投'],
    ['short_return', '退回数量与购买数量不符'],
    ['damage', '货损/不可售']
  ]
  const waits = [['wait_upstream', '等上游（供应商/平台）'], ['wait_courier', '等快递'], ['wait_warehouse', '等中转仓'], ['wait_customer', '等客户']]

  const submit = async () => {
    if (busy) return
    if (!application.trim()) { showToast('请填写本次售后申请标识', 'error'); return }
    if (!scenario) { showToast('请选择实际物流场景', 'error'); return }
    if (!nextStep.trim()) { showToast('请填写下一步', 'error'); return }
    if (!deadline) { showToast('请填写平台显示的实际处理截止时间', 'error'); return }
    if (wait && !nextCheck) { showToast('设置了等待对象，请填写下次复查时间', 'error'); return }
    setBusy(true)
    try {
      const created = await post('/business/cases', {
        shop_id: shop, order_ref: order, application_ref: application,
        kind: kind, scenario, original_qty: qty, deadline_at: deadline,
        wait_status: wait || '', next_check_at: wait ? nextCheck : undefined,
        initial_progress: progress || '', initial_next_step: nextStep
      }, data.me.id)
      // 建案截图落到案件对应任务的图文交流（与原版一致）
      await persistEvidence(entries, created.task_id, data.me.id)
      onClose(); showToast('售后案件已创建；未操作第三方平台'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }

  return (
    <motion.div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
      <motion.div onClick={e => e.stopPropagation()} initial={{ y: 24, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 12, opacity: 0 }} transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
        className="bg-surface rounded-[22px] p-6 w-full max-w-[650px] max-h-[85dvh] overflow-auto shadow-[0_30px_80px_rgba(93,64,28,.22)]">
        <div className="flex items-start justify-between">
          <div><span className="eyebrow">售后案件</span><h2 className="text-xl font-extrabold mt-1">创建售后处理事项</h2></div>
          <button onClick={onClose} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
        </div>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">店铺
          <select value={shop} onChange={e => setShop(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
            {shops.map(s => <option key={s.id} value={s.id}>{s.alias} {s.name}</option>)}
          </select>
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">订单内部标识（不要填写客户姓名/电话/地址）
          <input value={order} onChange={e => setOrder(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">本次售后申请标识（同订单新申请用不同标识）
          <input value={application} onChange={e => setApplication(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
        </label>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mt-4">
          <label className="block text-[13px] font-semibold text-ink-2">售后类型
            <select value={kind} onChange={e => setKind(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
              <option>仅退款</option><option>退货退款</option><option>物流异常</option><option>其他</option>
            </select>
          </label>
          <label className="block text-[13px] font-semibold text-ink-2">购买数量
            <input type="number" min="1" value={qty} onChange={e => setQty(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
          </label>
        </div>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">实际物流场景（必选，按平台/物流页现状）
          <select value={scenario} onChange={e => setScenario(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
            <option value="">请选择</option>
            {scenarios.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mt-4">
          <label className="block text-[13px] font-semibold text-ink-2">当前等待对象（可选）
            <select value={wait} onChange={e => setWait(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
              <option value="">暂不设置</option>
              {waits.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
          <label className="block text-[13px] font-semibold text-ink-2">下次复查时间（设置等待时必填）
            <input type="datetime-local" value={nextCheck} onChange={e => setNextCheck(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
          </label>
        </div>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">平台显示的实际处理截止时间
          <input type="datetime-local" value={deadline} onChange={e => setDeadline(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">已处理进度（必填，勿填客户个人信息）
          <textarea value={progress} onChange={e => setProgress(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[70px] text-base bg-white" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">下一步
          <textarea value={nextStep} onChange={e => setNextStep(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[70px] text-base bg-white" />
        </label>
        <ImageEvidencePicker entries={entries} onChange={setEntries} label="相关截图（选填）"
          hint="售后页、物流页截图；创建案件后自动附到案件记录。最多4张，总计2MB。" />
        <p className="source-note mt-3">等待不算结案；所有字段以人工核实为准，未核实的不要猜测。</p>
        <div className="flex justify-end mt-4"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '创建中…' : '建立独立处理案件'}</button></div>
      </motion.div>
    </motion.div>
  )
}

/* ── 店铺管理（老板）：新增 / 改名 / 负责人 / 目标 / 启停 / 变更记录 ── */
function emppName(data, id) {
  const e = data.employees.find(x => x.id === id)
  return e ? (e.name || e.username) : '未分配'
}

function ShopAdmin({ b, data, refresh, showToast }) {
  const [createOpen, setCreateOpen] = useState(false)
  const [managing, setManaging] = useState(null)
  return (
    <section className="panel p-5 rounded-lg mb-5">
      <div className="flex justify-between items-center mb-3">
        <h3 className="font-bold">店铺管理</h3>
        <button className="btn text-sm" onClick={() => setCreateOpen(true)}>新增店铺</button>
      </div>
      <div className="overflow-auto">
        <table className="w-full text-[13px] min-w-[560px]">
          <thead><tr className="text-left text-muted border-b border-line-strong">
            <th className="py-2 pr-4 font-semibold">店铺</th>
            <th className="py-2 pr-4 font-semibold">负责人</th>
            <th className="py-2 pr-4 font-semibold">参考目标</th>
            <th className="py-2 pr-4 font-semibold">状态</th>
            <th className="py-2 font-semibold"></th>
          </tr></thead>
          <tbody>
            {b.shops.map(s => (
              <tr key={s.id} className="border-b border-line last:border-0">
                <td className="py-2.5 pr-4 font-bold">{s.alias} · {s.name}</td>
                <td className="py-2.5 pr-4">{emppName(data, s.employee_id)}</td>
                <td className="py-2.5 pr-4">{s.target != null ? s.target : '—'}</td>
                <td className="py-2.5 pr-4">{s.enabled ? <span className="badge badge-green">启用</span> : <span className="badge">已停用</span>}</td>
                <td className="py-2.5 text-right"><button className="btn text-sm" onClick={() => setManaging(s)}>管理</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="source-note mt-2">停用只停止派任务，历史数据不删除；负责人变更会记录变更历史。</p>
      <AnimatePresence>
        {createOpen && <CreateShopModal data={data} onClose={() => setCreateOpen(false)} refresh={refresh} showToast={showToast} />}
        {managing && <ManageShopModal shop={managing} data={data} onClose={() => setManaging(null)} refresh={refresh} showToast={showToast} />}
      </AnimatePresence>
    </section>
  )
}

const fieldCls = 'w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-sm bg-white'

function CreateShopModal({ data, onClose, refresh, showToast }) {
  const [alias, setAlias] = useState('')
  const [name, setName] = useState('')
  const [employee, setEmployee] = useState(String(data.employees[0]?.id || ''))
  const [start, setStart] = useState('')
  const [startup, setStartup] = useState('false')
  const [busy, setBusy] = useState(false)
  const send = async () => {
    if (busy) return
    setBusy(true)
    try {
      await post('/business/shops', { alias: alias.trim(), name: name.trim(), employee_id: Number(employee), start_date: start, startup_enabled: startup === 'true' }, data.me.id)
      await refresh(true)
      showToast('店铺已新增')
      onClose()
    } catch (e) { showToast(e.message || '新增失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={480} label="新增店铺">
      <ModalHead eyebrow="不删除历史" title="新增店铺" onClose={onClose} />
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">代号（如 D/E）
        <input value={alias} onChange={e => setAlias(e.target.value)} maxLength={12} className={fieldCls} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">店名
        <input value={name} onChange={e => setName(e.target.value)} maxLength={100} className={fieldCls} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">负责人
        <select value={employee} onChange={e => setEmployee(e.target.value)} className={fieldCls}>
          {data.employees.map(e => <option key={e.id} value={String(e.id)}>{e.name || e.username}</option>)}
        </select>
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">启动日期
        <input type="date" value={start} onChange={e => setStart(e.target.value)} className={fieldCls} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">新店14天专项
        <select value={startup} onChange={e => setStartup(e.target.value)} className={fieldCls}>
          <option value="false">暂不启用</option>
          <option value="true">启用新店14天专项</option>
        </select>
      </label>
      <div className="flex justify-end mt-5">
        <button className="btn-primary text-sm" disabled={busy || !alias.trim() || !name.trim() || !start || !data.employees.length} onClick={send}>{busy ? '新增中…' : '新增店铺'}</button>
      </div>
    </ModalShell>
  )
}

function ManageShopModal({ shop, data, onClose, refresh, showToast }) {
  const [name, setName] = useState(shop.name || '')
  const [employee, setEmployee] = useState(String(shop.employee_id || ''))
  const [reason, setReason] = useState('')
  const [target, setTarget] = useState(shop.target != null ? String(shop.target) : '')
  const [enabled, setEnabled] = useState(shop.enabled ? 'true' : 'false')
  const [startup, setStartup] = useState(shop.startup_enabled ? 'true' : 'false')
  const [busy, setBusy] = useState(false)
  const [history, setHistory] = useState(null)
  const [err, setErr] = useState(null)
  const changed = String(shop.employee_id || '') !== employee
  const send = async () => {
    if (busy) return
    if (changed && !reason.trim()) { setErr('更换负责人需要填写原因'); return }
    setBusy(true); setErr(null)
    try {
      const body = { name: name.trim(), employee_id: Number(employee), target: Number(target || 0), enabled: enabled === 'true', startup_enabled: startup === 'true' }
      if (changed) body.assignment_reason = reason.trim()
      await post('/business/shops/' + shop.id, body, data.me.id)
      await refresh(true)
      showToast('店铺已更新')
      onClose()
    } catch (e) { setErr(e.message || '更新失败') }
    finally { setBusy(false) }
  }
  const loadHistory = async () => {
    try { setHistory((await api('/ops/business/shops/' + shop.id + '/assignments'))) }
    catch (e) { showToast(e.message, 'error') }
  }
  return (
    <ModalShell onClose={onClose} width={520} label="管理店铺">
      <ModalHead eyebrow="权限在服务端执行" title={'管理 ' + shop.alias + ' 店'} onClose={onClose} />
      <p className="source-note mt-2">店铺标识：{shop.id}</p>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">店铺名称
        <input value={name} onChange={e => setName(e.target.value)} className={fieldCls} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">负责人
        <select value={employee} onChange={e => setEmployee(e.target.value)} className={fieldCls}>
          {data.employees.map(e => <option key={e.id} value={String(e.id)}>{e.name || e.username}</option>)}
        </select>
      </label>
      {changed && (
        <label className="block text-[13px] font-semibold text-ink-2 mt-3">调整负责人原因（必填）
          <input value={reason} onChange={e => setReason(e.target.value)} className={fieldCls} />
        </label>
      )}
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3">
        <label className="block text-[13px] font-semibold text-ink-2">在售商品参考目标（非硬任务量）
          <input type="number" min="0" value={target} onChange={e => setTarget(e.target.value)} className={fieldCls} />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">运营状态
          <select value={enabled} onChange={e => setEnabled(e.target.value)} className={fieldCls}>
            <option value="true">启用</option>
            <option value="false">停用，历史不删除</option>
          </select>
        </label>
      </div>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">新店14天专项
        <select value={startup} onChange={e => setStartup(e.target.value)} className={fieldCls}>
          <option value="false">未启用</option>
          <option value="true">启用</option>
        </select>
      </label>
      <button className="text-accent-ink text-[13px] bg-transparent border-0 mt-3 px-2 py-2 md:py-1 min-h-[38px] md:min-h-0" onClick={loadHistory}>查看负责人变更记录</button>
      {history && (
        <div className="mt-2 border border-line rounded-lg p-3">
          {(!history.history || !history.history.length) && (!history.scheduled || !history.scheduled.length) && <p className="source-note">暂无变更记录</p>}
          {(history.history || []).map((x, i) => <p key={'h' + i} className="source-note py-0.5">{dt(x.changed)} · {emppName(data, x.previous_employee)} → {emppName(data, x.new_employee)} · {x.reason || '未填写原因'}</p>)}
          {(history.scheduled || []).map((x, i) => <p key={'s' + i} className="source-note py-0.5">预约 {dt(x.effective_at)} · {emppName(data, x.employee_id)} · {({ pending: '待执行', applied: '已生效', blocked: '需老板处理' })[x.status]}{x.error ? ' · ' + x.error : ''}</p>)}
        </div>
      )}
      {err && <p role="alert" className="text-danger text-[13px] mt-3">{err}</p>}
      <div className="flex justify-end mt-5">
        <button className="btn-primary text-sm" disabled={busy || !name.trim()} onClick={send}>{busy ? '保存中…' : '保存店铺设置'}</button>
      </div>
    </ModalShell>
  )
}

/* ── 订单导入（老板）：Excel/CSV 预览导入 + 批次撤销 + 汇总 ── */
function OrdersAdmin({ data, refresh, showToast }) {
  const [importOpen, setImportOpen] = useState(false)
  const [historyOpen, setHistoryOpen] = useState(false)
  return (
    <section className="panel p-5 rounded-lg mb-5">
      <div className="flex justify-between items-center mb-3 flex-wrap gap-2">
        <h3 className="font-bold">订单导入</h3>
        <div className="flex gap-2 flex-wrap">
          <button className="btn text-sm" onClick={() => setImportOpen(true)}>订单Excel/CSV预览导入</button>
          <button className="btn text-sm" onClick={() => setHistoryOpen(true)}>订单汇总与批次撤销</button>
        </div>
      </div>
      <p className="source-note">按原13列订单报表导入，不自动读取拍单软件；仅纳入选定店铺。源报表利润不是最终净利润。</p>
      <AnimatePresence>
        {importOpen && <OrdersImportModal data={data} onClose={() => setImportOpen(false)} refresh={refresh} showToast={showToast} />}
        {historyOpen && <OrderHistoryModal uid={data.me.id} onClose={() => setHistoryOpen(false)} refresh={refresh} showToast={showToast} />}
      </AnimatePresence>
    </section>
  )
}

function OrdersImportModal({ data, onClose, refresh, showToast }) {
  const [file, setFile] = useState(null)
  const [selected, setSelected] = useState(() => {
    const init = {}
    for (const s of data.business.shops) init[s.id] = ['A', 'B', 'C'].includes(s.alias)
    return init
  })
  const [busy, setBusy] = useState(false)
  const [batch, setBatch] = useState(null)
  const preview = async () => {
    if (!file) { showToast('请先选择文件', 'error'); return }
    if (file.size > 8000000) { showToast('文件超过8MB', 'error'); return }
    setBusy(true)
    try {
      const content = await new Promise((resolve, reject) => {
        const reader = new FileReader()
        reader.onload = () => resolve(String(reader.result).split(',')[1])
        reader.onerror = () => reject(new Error('读取文件失败'))
        reader.readAsDataURL(file)
      })
      const shopIds = Object.keys(selected).filter(k => selected[k])
      const r = await api('/ops/business/orders/preview', 'POST',
        { filename: file.name, content_base64: content, shop_ids: shopIds }, crypto.randomUUID())
      setBatch(r)
    } catch (e) { showToast(e.message || '预览失败', 'error') }
    finally { setBusy(false) }
  }
  if (batch) return <OrderPreviewModal batch={batch} uid={data.me.id} onClose={onClose} refresh={refresh} showToast={showToast} />
  return (
    <ModalShell onClose={onClose} width={560} label="订单导入">
      <ModalHead eyebrow="老板专属明细" title="订单Excel/CSV预览" onClose={onClose} />
      <p className="source-note mt-3">按原13列订单报表导入，不自动读取拍单软件；仅纳入选定店铺。源报表利润不是最终净利润。原历史基准未伪装成实时订单。</p>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">选择 .xlsx 或 UTF-8 CSV 文件（≤8MB）
        <input type="file" accept=".xlsx,.csv" onChange={e => setFile(e.target.files[0] || null)}
          className="w-full mt-1 text-[13px] file:mr-3 file:px-3 file:py-2 file:rounded-lg file:border file:border-line-strong file:bg-white file:text-[13px]" />
      </label>
      <div className="mt-4">
        <p className="text-[13px] font-semibold text-ink-2 mb-2">纳入哪些店铺</p>
        <div className="flex gap-4 flex-wrap">
          {data.business.shops.map(s => (
            <label key={s.id} className="flex items-center gap-2 text-[13px] text-ink-2">
              <input type="checkbox" checked={!!selected[s.id]} onChange={e => setSelected(v => ({ ...v, [s.id]: e.target.checked }))} className="w-4 h-4" />
              {s.alias} {s.name}
            </label>
          ))}
        </div>
      </div>
      <div className="flex justify-end mt-5">
        <button className="btn-primary text-sm" disabled={busy || !file} onClick={preview}>{busy ? '解析中…' : '只预览，不导入'}</button>
      </div>
    </ModalShell>
  )
}

function OrderPreviewModal({ batch, uid, onClose, refresh, showToast }) {
  const [accept, setAccept] = useState('false')
  const [correction, setCorrection] = useState('false')
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const s = batch.summary || {}
  const statusText = { new: '待导入', unmapped: '未纳入试点', duplicate: '重复不增加', conflict: '订正冲突', invalid: '无效' }
  const confirm = async () => {
    if (busy) return
    if (s.conflicts > 0 && correction === 'true' && !note.trim()) { showToast('有冲突时须填写订正依据', 'error'); return }
    setBusy(true)
    try {
      await post('/business/orders/batches/' + batch.id + '/confirm',
        { accept_warnings: accept === 'true', apply_corrections: correction === 'true', correction_note: note.trim() }, uid)
      await refresh(true)
      showToast('批次已导入')
      onClose()
    } catch (e) { showToast(e.message || '导入失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={820} label="订单预览">
      <ModalHead eyebrow="确认前不写入订单" title={'核对 ' + batch.filename} onClose={onClose} />
      <p className="text-[13px] text-ink-2 mt-3">总行数 {s.rows} · 匹配试点 {s.matched} · 未纳入 {s.unmapped} · 无效 {s.invalid} · 重复 {s.duplicates} · 订正冲突 {s.conflicts} · 待核实警告 {s.warnings}</p>
      {batch.preview_note && <p className="source-note">{batch.preview_note}</p>}
      <div className="overflow-auto mt-3 max-h-[42vh]">
        <table className="w-full text-[12px] min-w-[760px]">
          <thead><tr className="text-left text-muted border-b border-line-strong">
            <th className="py-2 pr-3 font-semibold">行</th><th className="py-2 pr-3 font-semibold">状态</th><th className="py-2 pr-3 font-semibold">来源店铺</th><th className="py-2 pr-3 font-semibold">订单编号</th><th className="py-2 pr-3 font-semibold">报表利润</th><th className="py-2 font-semibold">错误/提示</th>
          </tr></thead>
          <tbody>
            {(batch.rows || []).map(r => (
              <tr key={r.line} className="border-b border-line last:border-0">
                <td className="py-1.5 pr-3">{r.line}</td>
                <td className="py-1.5 pr-3">{statusText[r.status] || r.status}</td>
                <td className="py-1.5 pr-3">{r.source_shop_name || '—'}</td>
                <td className="py-1.5 pr-3">{r.record?.order_ref || '—'}</td>
                <td className="py-1.5 pr-3">{cash(r.record?.amounts_cents?.['利润'])}</td>
                <td className="py-1.5">{r.message || r.warning || ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-4">
        <label className="block text-[13px] font-semibold text-ink-2">利润差异已核实
          <select value={accept} onChange={e => setAccept(e.target.value)} className={fieldCls}>
            <option value="false">尚未核实</option>
            <option value="true">已核实并保留源报表利润</option>
          </select>
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">冲突订正处理
          <select value={correction} onChange={e => setCorrection(e.target.value)} className={fieldCls}>
            <option value="false">不覆盖冲突，先核对</option>
            <option value="true">已核实，按本批次订正并保留版本</option>
          </select>
        </label>
      </div>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">订正依据（有冲突时必填）
        <input value={note} onChange={e => setNote(e.target.value)} className={fieldCls} />
      </label>
      {s.invalid > 0
        ? <p className="text-danger text-[13px] mt-4">存在无效行，请修正源报表后重新预览。</p>
        : <div className="flex justify-end mt-5"><button className="btn-primary text-sm" disabled={busy} onClick={confirm}>{busy ? '导入中…' : '确认导入本批次'}</button></div>}
    </ModalShell>
  )
}

function OrderHistoryModal({ uid, onClose, refresh, showToast }) {
  const [result, setResult] = useState(null)
  const [undoing, setUndoing] = useState(null)
  useEffect(() => {
    (async () => {
      try { setResult(await api('/ops/business/orders')) }
      catch (e) { showToast(e.message, 'error') }
    })()
  }, []) // eslint-disable-line
  const undo = async b => {
    if (undoing === b.id) return
    setUndoing(b.id)
    try {
      await post('/business/orders/batches/' + b.id + '/undo', {}, uid)
      setResult(await api('/ops/business/orders'))
      await refresh(true)
      showToast('批次已撤销')
    } catch (e) { showToast(e.message || '撤销失败', 'error') }
    finally { setUndoing(null) }
  }
  const statusText = { preview: '待确认', committed: '已导入', reverted: '已撤销' }
  return (
    <ModalShell onClose={onClose} width={640} label="订单批次">
      <ModalHead eyebrow="来源报表口径" title="已确认导入与批次历史" onClose={onClose} />
      {!result ? <p className="text-muted text-[13px] mt-4">加载中…</p> : (
        <>
          <p className="text-[13px] text-ink-2 mt-3">{result.summary?.note}</p>
          <p className="source-note">数据截至 {result.summary?.latest_order_time || '尚无已导入订单'}</p>
          <div className="mt-3 border border-line rounded-lg p-3">
            {(result.summary?.shops || []).map(s => (
              <p key={s.alias} className="source-note py-0.5">{s.alias} · {s.orders}单 · 销售额 {cash(s.sales_cents)} · 来源报表利润 {cash(s.report_profit_cents)}</p>
            ))}
          </div>
          <div className="mt-3">
            {(result.batches || []).map(b => (
              <div key={b.id} className="py-2.5 border-b border-line last:border-0 flex items-center gap-2 flex-wrap">
                <div className="flex-1 min-w-[200px]">
                  <b className="text-[13px]">{b.filename}</b>
                  <p className="source-note">{dt(b.created)} · {statusText[b.status] || b.status}</p>
                </div>
                {b.status === 'committed' && (
                  <button className="btn text-sm text-danger" disabled={undoing === b.id} onClick={() => undo(b)}>撤销此批次（保留版本）</button>
                )}
              </div>
            ))}
            {!(result.batches || []).length && <p className="text-muted text-[13px]">暂无导入批次</p>}
          </div>
        </>
      )}
    </ModalShell>
  )
}

/* ── 商品经营记录：登记 / 指标 / 出单观察 / ROI / 首单利润 / 下架 / 库存 ── */
function ProductsAdmin({ b, data, refresh, showToast }) {
  const [modal, setModal] = useState(null)
  const products = b.products || []
  const shopName = id => { const x = b.shops.find(v => v.id === id); return x ? (x.alias + ' ' + x.name) : '—' }
  return (
    <section className="panel p-5 rounded-lg mb-5">
      <div className="flex justify-between items-center mb-3 flex-wrap gap-2">
        <h3 className="font-bold">商品经营记录</h3>
        <div className="flex gap-2 flex-wrap">
          <button className="btn text-sm" onClick={() => setModal({ type: 'template' })}>调整经营模板</button>
          <button className="btn text-sm" onClick={() => setModal({ type: 'create' })}>记录本店商品</button>
        </div>
      </div>
      <p className="source-note mb-2">只记录已核实数据；缺失留空，不要填 0。ROI 仅记录建议与审批，不创建投放、不增加预算。</p>
      <div className="overflow-auto">
        <table className="w-full text-[13px] min-w-[760px]">
          <thead><tr className="text-left text-muted border-b border-line-strong">
            <th className="py-2 pr-3 font-semibold">店铺</th>
            <th className="py-2 pr-3 font-semibold">SKU / 商品</th>
            <th className="py-2 pr-3 font-semibold">曝光</th>
            <th className="py-2 pr-3 font-semibold">点击</th>
            <th className="py-2 pr-3 font-semibold">首单利润</th>
            <th className="py-2 pr-3 font-semibold">状态</th>
            <th className="py-2 font-semibold">操作</th>
          </tr></thead>
          <tbody>
            {products.map(g => (
              <tr key={g.id} className="border-b border-line last:border-0 align-top">
                <td className="py-2.5 pr-3">{shopName(g.shop_id)}</td>
                <td className="py-2.5 pr-3"><b>{g.sku}</b><br /><span className="text-muted">{g.name}</span></td>
                <td className="py-2.5 pr-3">{g.impressions ?? <span className="text-muted">未核实</span>}</td>
                <td className="py-2.5 pr-3">{g.clicks ?? <span className="text-muted">未核实</span>}</td>
                <td className="py-2.5 pr-3">{g.first_profit_cents != null ? cash(g.first_profit_cents) : '—'}</td>
                <td className="py-2.5 pr-3">{g.metrics_valid ? <span className="badge badge-green">已核实</span> : <span className="badge">未核实</span>}</td>
                <td className="py-2.5">
                  <div className="flex gap-1.5 flex-wrap">
                    <button className="btn text-xs" onClick={() => setModal({ type: 'metrics', p: g })}>更新数据</button>
                    <button className="btn text-xs" onClick={() => setModal({ type: 'sales', p: g })}>出单观察</button>
                    <button className="btn text-xs" onClick={() => setModal({ type: 'roi', p: g })}>ROI建议</button>
                    <button className="btn text-xs" onClick={() => setModal({ type: 'first', p: g })}>首单利润</button>
                    <button className="btn text-xs text-danger" onClick={() => setModal({ type: 'delist', p: g })}>登记下架</button>
                  </div>
                </td>
              </tr>
            ))}
            {!products.length && <tr><td colSpan={7} className="py-6 text-center text-muted">还没有商品记录</td></tr>}
          </tbody>
        </table>
      </div>
      <div className="mt-4 border-t border-line pt-3">
        <p className="text-[13px] font-semibold text-ink-2 mb-2">各店实际在售数量（人工核实）</p>
        <div className="flex gap-2 flex-wrap">
          {b.shops.map(sh => (
            <button key={sh.id} className="btn text-sm" onClick={() => setModal({ type: 'inventory', shop: sh })}>
              {sh.alias}：{sh.inventory_count != null ? sh.inventory_count + ' 件' : '未登记'}
            </button>
          ))}
        </div>
      </div>
      <AnimatePresence>
        {modal?.type === 'create' && <CreateProductModal b={b} data={data} onClose={() => setModal(null)} refresh={refresh} showToast={showToast} />}
        {modal?.type === 'metrics' && <ProductMetricsModal p={modal.p} data={data} onClose={() => setModal(null)} refresh={refresh} showToast={showToast} />}
        {modal?.type === 'sales' && <ProductSalesModal p={modal.p} data={data} onClose={() => setModal(null)} refresh={refresh} showToast={showToast} />}
        {modal?.type === 'roi' && <ProductRoiModal p={modal.p} data={data} onClose={() => setModal(null)} refresh={refresh} showToast={showToast} />}
        {modal?.type === 'first' && <FirstOrderModal p={modal.p} data={data} onClose={() => setModal(null)} refresh={refresh} showToast={showToast} />}
        {modal?.type === 'delist' && <DelistModal p={modal.p} data={data} onClose={() => setModal(null)} refresh={refresh} showToast={showToast} />}
        {modal?.type === 'inventory' && <InventoryModal shop={modal.shop} data={data} onClose={() => setModal(null)} refresh={refresh} showToast={showToast} />}
        {modal?.type === 'template' && <TemplateModal t={b.templates} data={data} onClose={() => setModal(null)} refresh={refresh} showToast={showToast} />}
      </AnimatePresence>
    </section>
  )
}

function ModalActions({ busy, label, onClick, disabled }) {
  return (
    <div className="flex justify-end mt-5">
      <button className="btn-primary text-sm" disabled={busy || disabled} onClick={onClick}>{busy ? '保存中…' : label}</button>
    </div>
  )
}

function CreateProductModal({ b, data, onClose, refresh, showToast }) {
  const shops = b.shops.filter(s => s.enabled)
  const [shopId, setShopId] = useState(shops[0]?.id || '')
  const [sku, setSku] = useState('')
  const [name, setName] = useState('')
  const [listed, setListed] = useState('')
  const [source, setSource] = useState('')
  const [impressions, setImpressions] = useState('')
  const [clicks, setClicks] = useState('')
  const [valid, setValid] = useState('false')
  const [busy, setBusy] = useState(false)
  const send = async () => {
    setBusy(true)
    try {
      await post('/business/products', {
        shop_id: shopId, sku: sku.trim(), name: name.trim(), listed_at: listed, source: source.trim(),
        impressions: impressions === '' ? null : Number(impressions),
        clicks: clicks === '' ? null : Number(clicks), metrics_valid: valid === 'true'
      }, data.me.id)
      await refresh(true); showToast('商品记录已保存'); onClose()
    } catch (e) { showToast(e.message || '保存失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={520} label="记录商品">
      <ModalHead eyebrow="只记录已核实数据" title="记录本店商品" onClose={onClose} />
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">店铺
        <select value={shopId} onChange={e => setShopId(e.target.value)} className={fieldCls}>
          {shops.map(s => <option key={s.id} value={s.id}>{s.alias} {s.name}</option>)}
        </select>
      </label>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3">
        <label className="block text-[13px] font-semibold text-ink-2">SKU
          <input value={sku} onChange={e => setSku(e.target.value)} className={fieldCls} />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">实际上架时间
          <input type="datetime-local" value={listed} onChange={e => setListed(e.target.value)} className={fieldCls} />
        </label>
      </div>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">商品完整名称
        <input value={name} onChange={e => setName(e.target.value)} className={fieldCls} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">数据来源
        <input value={source} onChange={e => setSource(e.target.value)} className={fieldCls} />
      </label>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3">
        <label className="block text-[13px] font-semibold text-ink-2">曝光（缺失留空）
          <input type="number" min="0" value={impressions} onChange={e => setImpressions(e.target.value)} className={fieldCls} />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">点击（缺失留空）
          <input type="number" min="0" value={clicks} onChange={e => setClicks(e.target.value)} className={fieldCls} />
        </label>
      </div>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">是否核实数据有效
        <select value={valid} onChange={e => setValid(e.target.value)} className={fieldCls}>
          <option value="false">未核实</option>
          <option value="true">已核实有效</option>
        </select>
      </label>
      <ModalActions busy={busy} label="保存商品记录" onClick={send} disabled={!shopId || !sku.trim() || !name.trim()} />
    </ModalShell>
  )
}

function ProductMetricsModal({ p, data, onClose, refresh, showToast }) {
  const [impressions, setImpressions] = useState(p.impressions ?? '')
  const [clicks, setClicks] = useState(p.clicks ?? '')
  const [valid, setValid] = useState(p.metrics_valid ? 'true' : 'false')
  const [source, setSource] = useState(p.metrics_source || '')
  const [busy, setBusy] = useState(false)
  const send = async () => {
    setBusy(true)
    try {
      await post('/business/products/' + p.id + '/metrics', {
        impressions: impressions === '' ? null : Number(impressions),
        clicks: clicks === '' ? null : Number(clicks), metrics_valid: valid === 'true', source: source.trim()
      }, data.me.id)
      await refresh(true); showToast('实际数据已更新'); onClose()
    } catch (e) { showToast(e.message || '更新失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={480} label="更新数据">
      <ModalHead eyebrow="缺失不是零" title="更新商品人工核实数据" onClose={onClose} />
      <p className="source-note mt-2">{p.sku} · {p.name}</p>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3">
        <label className="block text-[13px] font-semibold text-ink-2">曝光（缺失留空）
          <input type="number" min="0" value={impressions} onChange={e => setImpressions(e.target.value)} className={fieldCls} />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">点击（缺失留空）
          <input type="number" min="0" value={clicks} onChange={e => setClicks(e.target.value)} className={fieldCls} />
        </label>
      </div>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">数据是否实际核实有效
        <select value={valid} onChange={e => setValid(e.target.value)} className={fieldCls}>
          <option value="false">未核实</option>
          <option value="true">已核实有效</option>
        </select>
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">数据来源
        <input value={source} onChange={e => setSource(e.target.value)} className={fieldCls} />
      </label>
      <ModalActions busy={busy} label="更新实际数据" onClick={send} />
    </ModalShell>
  )
}

function ProductSalesModal({ p, data, onClose, refresh, showToast }) {
  const [day, setDay] = useState('')
  const [qty, setQty] = useState('')
  const [source, setSource] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const send = async () => {
    if (qty === '') { setErr('未提供出单件数，不能默认为0'); return }
    setBusy(true); setErr(null)
    try {
      await post('/business/products/' + p.id + '/sales', { day, quantity: Number(qty), source: source.trim() }, data.me.id)
      await refresh(true); showToast('出单观察已保存'); onClose()
    } catch (e) { setErr(e.message || '保存失败') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={460} label="出单观察">
      <ModalHead eyebrow="人工数据" title="记录逐商品出单观察" onClose={onClose} />
      <p className="source-note mt-2">{p.sku} · {p.name}</p>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">观察日期
        <input type="date" value={day} onChange={e => setDay(e.target.value)} className={fieldCls} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">当日实际出单件数（无数据不能填0）
        <input type="number" min="0" value={qty} onChange={e => setQty(e.target.value)} className={fieldCls} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">核实来源
        <input value={source} onChange={e => setSource(e.target.value)} className={fieldCls} />
      </label>
      {err && <p role="alert" className="text-danger text-[13px] mt-2">{err}</p>}
      <ModalActions busy={busy} label="保存出单观察" onClick={send} disabled={!day} />
    </ModalShell>
  )
}

function ProductRoiModal({ p, data, onClose, refresh, showToast }) {
  const [advice, setAdvice] = useState('')
  const [busy, setBusy] = useState(false)
  const send = async () => {
    setBusy(true)
    try {
      await post('/business/products/' + p.id + '/roi-propose', { advice: advice.trim() }, data.me.id)
      await refresh(true); showToast('已提交老板评估'); onClose()
    } catch (e) { showToast(e.message || '提交失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={480} label="ROI建议">
      <ModalHead eyebrow="非全店托管" title="单商品ROI建议" onClose={onClose} />
      <p className="source-note mt-2">必须先由老板授权该商品；仅记录建议与审批，不创建投放、不增加预算。</p>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">商品条件与建议
        <textarea value={advice} onChange={e => setAdvice(e.target.value)} className={fieldCls + ' min-h-[90px]'} />
      </label>
      <ModalActions busy={busy} label="提交老板评估" onClick={send} disabled={!advice.trim()} />
    </ModalShell>
  )
}

const COST_ITEMS = [
  ['sale_price', '本单销售金额'], ['purchase_cost', '实际采购金额'], ['platform_fee', '平台费用'],
  ['advertising_cost', '本单广告归属'], ['fulfillment_cost', '仓配/快递'], ['commission', '达人佣金'], ['service_fee', '增值服务费']
]

function FirstOrderModal({ p, data, onClose, refresh, showToast }) {
  const [order, setOrder] = useState('')
  const [source, setSource] = useState('')
  const [costs, setCosts] = useState({})
  const [included, setIncluded] = useState({})
  const [confirm, setConfirm] = useState('false')
  const [advice, setAdvice] = useState('')
  const [busy, setBusy] = useState(false)
  const send = async () => {
    setBusy(true)
    try {
      const body = {
        order_ref: order.trim(), source: source.trim(),
        costs: Object.fromEntries(COST_ITEMS.map(([k]) => [k, costs[k] === '' || costs[k] === undefined ? null : costs[k]])),
        included_in_purchase: Object.keys(included).filter(k => included[k]),
        allocation_confirmed: confirm === 'true', advice: advice.trim()
      }
      await post('/business/products/' + p.id + '/first-order', body, data.me.id)
      await refresh(true); showToast('首单利润已核算'); onClose()
    } catch (e) { showToast(e.message || '核算失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={560} label="首单利润">
      <ModalHead eyebrow="精确到分" title="首单利润核算" onClose={onClose} />
      <p className="source-note mt-2">{p.sku} · {p.name}</p>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3">
        <label className="block text-[13px] font-semibold text-ink-2">首单内部标识
          <input value={order} onChange={e => setOrder(e.target.value)} className={fieldCls} />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">成本核实来源
          <input value={source} onChange={e => setSource(e.target.value)} className={fieldCls} />
        </label>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3">
        {COST_ITEMS.map(([k, label]) => (
          <label key={k} className="block text-[13px] font-semibold text-ink-2">{label}（未知留空）
            <input type="number" step="0.01" value={costs[k] ?? ''} onChange={e => setCosts(v => ({ ...v, [k]: e.target.value }))} className={fieldCls} />
            {!['sale_price', 'purchase_cost'].includes(k) && (
              <span className="flex items-center gap-1.5 text-[12px] text-muted mt-1 font-normal">
                <input type="checkbox" className="w-4 h-4" checked={!!included[k]} onChange={e => setIncluded(v => ({ ...v, [k]: e.target.checked }))} />
                已含采购/拍单费用，不重复扣
              </span>
            )}
          </label>
        ))}
      </div>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">费用归属核实
        <select value={confirm} onChange={e => setConfirm(e.target.value)} className={fieldCls}>
          <option value="false">尚未核实</option>
          <option value="true">已核实，没有重复扣费</option>
        </select>
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">给老板的建议
        <textarea value={advice} onChange={e => setAdvice(e.target.value)} className={fieldCls + ' min-h-[70px]'} />
      </label>
      <ModalActions busy={busy} label="核算并按需提交审批" onClick={send} />
    </ModalShell>
  )
}

function DelistModal({ p, data, onClose, refresh, showToast }) {
  const [busy, setBusy] = useState(false)
  const send = async () => {
    setBusy(true)
    try {
      await post('/business/products/' + p.id + '/delist', { platform_confirmed: true }, data.me.id)
      await refresh(true); showToast('已登记下架结果'); onClose()
    } catch (e) { showToast(e.message || '登记失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={460} label="登记下架">
      <ModalHead eyebrow="下架不是删除" title="登记实际下架结果" onClose={onClose} />
      <p className="source-note mt-2">仅允许上架满7天且有效数据明确零曝光、零点击；请在平台按规则完成下架后确认。本工作台不自动操作。</p>
      <p className="text-[13px] text-ink-2 mt-2">{p.sku} · {p.name}</p>
      <ModalActions busy={busy} label="已在平台实际下架" onClick={send} />
    </ModalShell>
  )
}

function InventoryModal({ shop, data, onClose, refresh, showToast }) {
  const [count, setCount] = useState(shop.inventory_count ?? '')
  const [source, setSource] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const send = async () => {
    if (count === '') { setErr('请输入已核实的实际数量，不能把缺失填成0'); return }
    setBusy(true); setErr(null)
    try {
      await post('/business/shops/' + shop.id + '/inventory', { count: Number(count), source: source.trim() }, data.me.id)
      await refresh(true); showToast('实际数量已保存'); onClose()
    } catch (e) { setErr(e.message || '保存失败') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={460} label="在售数量">
      <ModalHead eyebrow="弹性参考" title={'记录 ' + shop.alias + ' 店实际在售数量'} onClose={onClose} />
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">实际在售商品数
        <input type="number" min="0" value={count} onChange={e => setCount(e.target.value)} className={fieldCls} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">人工核实的数据来源
        <input value={source} onChange={e => setSource(e.target.value)} className={fieldCls} />
      </label>
      {err && <p role="alert" className="text-danger text-[13px] mt-2">{err}</p>}
      <ModalActions busy={busy} label="保存实际数量" onClick={send} />
    </ModalShell>
  )
}

/* ── 案件处理：事实/完成步骤/结案 + 暂缓/费用/升级 ── */
const WAIT_STATES = [['wait_upstream', '上游'], ['wait_courier', '快递'], ['wait_warehouse', '中转仓'], ['wait_customer', '客户']]
const COST_KINDS = [['shipping', '二次退货运费'], ['goods_loss', '内部货损'], ['upstream_loss', '上游无法退回损失']]
const COST_MODES = [['pdd_pickup', '拼多多上门取件'], ['insurance', '运费险理赔/抵扣'], ['self_paid', '己方自行承担']]

function CaseOpsModal({ caseId, data, onClose, refresh, showToast }) {
  const [c, setC] = useState(null)
  const [facts, setFacts] = useState({})
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState(null)
  const [sub, setSub] = useState(null) // 'wait' | 'cost' | 'escalate'
  const load = async () => {
    try {
      const r = await api('/ops/business/cases/' + caseId)
      setC(r)
      setFacts(prev => {
        const next = { ...prev }
        for (const [k, v] of Object.entries(r.facts || {})) if (v != null && v !== '' && next[k] === undefined) next[k] = String(v)
        return next
      })
    } catch (e) { setErr(e.message) }
  }
  useEffect(() => { load() }, [caseId]) // eslint-disable-line
  const step = c?.steps?.find(x => x.status === 'pending')
  const requiredFact = step?.required_fact || ''
  const saveFacts = async () => {
    const changed = {}
    for (const [k, v] of Object.entries(facts)) {
      if (v !== '' && v != null && String(c?.facts?.[k] ?? '') !== String(v)) changed[k] = v
    }
    if (Object.keys(changed).length) {
      await post('/business/cases/' + caseId + '/facts', { version: c.version, facts: changed }, data.me.id)
      const saved = await api('/ops/business/cases/' + caseId)
      setC(saved)
      return saved
    }
    return c
  }
  const completeStep = async () => {
    if (busy) return
    setBusy(true); setErr(null)
    try {
      await saveFacts()
      await post('/business/cases/' + caseId + '/step', { step_id: step.id, note: note.trim() }, data.me.id)
      await refresh(true); showToast('步骤已完成'); onClose()
    } catch (e) { setErr(e.message || '提交失败') }
    finally { setBusy(false) }
  }
  const closeCase = async () => {
    if (busy) return
    setBusy(true); setErr(null)
    try {
      await saveFacts()
      await post('/business/cases/' + caseId + '/close', { note: note.trim() }, data.me.id)
      await refresh(true); showToast('已提交结案，等老板验收'); onClose()
    } catch (e) { setErr(e.message || '提交失败') }
    finally { setBusy(false) }
  }
  const saveOnly = async () => {
    if (busy) return
    setBusy(true); setErr(null)
    try {
      await saveFacts()
      await refresh(true); showToast('记录已保存，步骤仍保持未完成'); onClose()
    } catch (e) { setErr(e.message || '保存失败') }
    finally { setBusy(false) }
  }
  if (!c) {
    return (
      <ModalShell onClose={onClose} width={560} label="案件">
        <ModalHead eyebrow="售后" title="加载案件…" onClose={onClose} />
        {err && <p className="text-danger text-[13px] mt-3">{err}</p>}
      </ModalShell>
    )
  }
  return (
    <ModalShell onClose={onClose} width={620} label="处理案件">
      <ModalHead eyebrow={'实际结果分开记录'} title={'售后 · ' + (caseStateNames[c.status] || c.status)} onClose={onClose} />
      <p className="text-[14px] text-ink font-semibold mt-3">{c.next_action}</p>
      <p className="source-note">平台截止 {dt(c.deadline_at)} · 当前任务状态 {c.task_status}</p>
      {c.facts?.initial_progress && <p className="text-[13px] text-ink-2 mt-2">已处理：{c.facts.initial_progress}</p>}
      {c.facts?.initial_next_step && <p className="text-[13px] text-ink-2 mt-1">下一步：{c.facts.initial_next_step}</p>}
      {(c.steps || []).length > 0 && (
        <div className="mt-3 border border-line rounded-lg p-3">
          {(c.steps || []).map(st => (
            <p key={st.position} className="text-[13px] py-0.5">
              <b>{st.status === 'done' ? '✓' : '○'} 步骤 {st.position}：</b>{st.instruction}{st.completed_at ? ' · ' + dt(st.completed_at) : ''}
            </p>
          ))}
        </div>
      )}
      {step && requiredFact && (
        <label className="block text-[13px] font-semibold text-ink-2 mt-3">当前步骤需核实：{requiredFact}
          <textarea value={facts[requiredFact] ?? ''} onChange={e => setFacts(v => ({ ...v, [requiredFact]: e.target.value }))}
            className={fieldCls + ' min-h-[70px]'} placeholder="只填实际核实到的内容，未核实不要猜" />
        </label>
      )}
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">本次处理说明
        <textarea value={note} onChange={e => setNote(e.target.value)} className={fieldCls + ' min-h-[60px]'} />
      </label>
      {(c.closure_errors || []).length > 0 && (
        <p className="text-[13px] mt-2" style={{ color: '#b42318' }}>结案前还需：{c.closure_errors.join('；')}</p>
      )}
      <div className="flex gap-2 mt-4 flex-wrap">
        {c.task_status === 'active' && (
          step
            ? <button className="btn-primary text-sm" disabled={busy} onClick={completeStep}>完成当前步骤（已实际核实）</button>
            : <button className="btn-primary text-sm" disabled={busy} onClick={closeCase}>提交结案，由老板最终验收</button>
        )}
        <button className="btn text-sm" disabled={busy} onClick={saveOnly}>只保存实际记录，不完成步骤</button>
      </div>
      <details className="mt-4 border-t border-line pt-3">
        <summary className="text-accent-ink text-[13px] cursor-pointer">其他操作（暂缓 / 升级 / 费用）</summary>
        <div className="flex gap-2 flex-wrap mt-2">
          <button className="btn text-sm" onClick={() => setSub('wait')}>暂缓并登记等待对象/下次复查</button>
          <button className="btn text-sm text-danger" onClick={() => setSub('escalate')}>遇到问题：升级老板</button>
          <button className="btn text-sm" onClick={() => setSub('cost')}>登记二次运费或独立损失</button>
        </div>
      </details>
      {err && <p role="alert" className="text-danger text-[13px] mt-3">{err}</p>}
      <AnimatePresence>
        {sub === 'wait' && <CaseWaitModal caseId={caseId} uid={data.me.id} onClose={() => setSub(null)} onDone={async () => { setSub(null); await refresh(true); showToast('已登记等待与复查'); onClose() }} showToast={showToast} />}
        {sub === 'cost' && <CaseCostModal caseId={caseId} uid={data.me.id} onClose={() => setSub(null)} onDone={async () => { setSub(null); await refresh(true); showToast('实际费用已保存'); onClose() }} showToast={showToast} />}
        {sub === 'escalate' && <CaseEscalateModal caseId={caseId} uid={data.me.id} onClose={() => setSub(null)} onDone={async () => { setSub(null); await refresh(true); showToast('已升级老板'); onClose() }} showToast={showToast} />}
      </AnimatePresence>
    </ModalShell>
  )
}

function CaseWaitModal({ caseId, uid, onClose, onDone, showToast }) {
  const [state, setState] = useState('wait_upstream')
  const [reason, setReason] = useState('')
  const [progress, setProgress] = useState('')
  const [next, setNext] = useState('')
  const [busy, setBusy] = useState(false)
  const send = async () => {
    if (busy) return
    if (!next) { showToast('请设置下次复查时间', 'error'); return }
    setBusy(true)
    try {
      await post('/business/cases/' + caseId + '/wait', { status: state, reason: reason.trim(), progress: progress.trim(), next_check_at: next }, uid)
      await onDone()
    } catch (e) { showToast(e.message || '保存失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={480} label="暂缓">
      <ModalHead eyebrow="不能假装已完成" title="保留进度并安排复查" onClose={onClose} />
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">等待对象
        <select value={state} onChange={e => setState(e.target.value)} className={fieldCls}>
          {WAIT_STATES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">等待原因
        <input value={reason} onChange={e => setReason(e.target.value)} className={fieldCls} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">已经完成的进度
        <textarea value={progress} onChange={e => setProgress(e.target.value)} className={fieldCls + ' min-h-[60px]'} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">下次复查时间（必填）
        <input type="datetime-local" value={next} onChange={e => setNext(e.target.value)} className={fieldCls} />
      </label>
      <ModalActions busy={busy} label="保存等待，继续下一任务" onClick={send} disabled={!next} />
    </ModalShell>
  )
}

function CaseCostModal({ caseId, uid, onClose, onDone, showToast }) {
  const [kind, setKind] = useState('shipping')
  const [mode, setMode] = useState('pdd_pickup')
  const [ref, setRef] = useState('')
  const [amount, setAmount] = useState('')
  const [recovered, setRecovered] = useState('')
  const [proof, setProof] = useState('')
  const [distinct, setDistinct] = useState('false')
  const [busy, setBusy] = useState(false)
  const send = async () => {
    if (busy) return
    setBusy(true)
    try {
      await post('/business/cases/' + caseId + '/cost', {
        kind, mode: kind === 'shipping' ? mode : null, ref: ref.trim(), amount: amount === '' ? '' : amount,
        recovered: recovered === '' ? null : recovered, proof: proof.trim(), distinct_loss_confirmed: distinct === 'true'
      }, uid)
      await onDone()
    } catch (e) { showToast(e.message || '保存失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={520} label="登记费用">
      <ModalHead eyebrow="不重复扣费" title="登记实际运费或售后损失" onClose={onClose} />
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3">
        <label className="block text-[13px] font-semibold text-ink-2">费用类别
          <select value={kind} onChange={e => setKind(e.target.value)} className={fieldCls}>
            {COST_KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">二次运费采用方式
          <select value={mode} onChange={e => setMode(e.target.value)} className={fieldCls} disabled={kind !== 'shipping'}>
            {COST_MODES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
      </div>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3">
        <label className="block text-[13px] font-semibold text-ink-2">本笔费用唯一凭据标识
          <input value={ref} onChange={e => setRef(e.target.value)} className={fieldCls} />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">实际运费/损失金额
          <input type="number" step="0.01" value={amount} onChange={e => setAmount(e.target.value)} className={fieldCls} />
        </label>
      </div>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">实际已赔付/抵扣金额（未核实留空，确认无赔付填0）
        <input type="number" step="0.01" value={recovered} onChange={e => setRecovered(e.target.value)} className={fieldCls} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">实际费用及损失依据
        <textarea value={proof} onChange={e => setProof(e.target.value)} className={fieldCls + ' min-h-[60px]'} />
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">独立损失与退款差额是否已核实不重复
        <select value={distinct} onChange={e => setDistinct(e.target.value)} className={fieldCls}>
          <option value="false">尚未核实</option>
          <option value="true">已核实，不重复计入</option>
        </select>
      </label>
      <p className="source-note mt-2">方式不代表免费或一定理赔；相同凭据补充赔付结果不会再扣一次费用。</p>
      <ModalActions busy={busy} label="保存实际费用" onClick={send} disabled={!ref.trim() || amount === ''} />
    </ModalShell>
  )
}

function CaseEscalateModal({ caseId, uid, onClose, onDone, showToast }) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const send = async () => {
    if (busy) return
    setBusy(true)
    try {
      await post('/business/cases/' + caseId + '/escalate', { reason: reason.trim() }, uid)
      await onDone()
    } catch (e) { showToast(e.message || '提交失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={480} label="升级老板">
      <ModalHead eyebrow="老板待我处理" title="升级异常售后" onClose={onClose} />
      <p className="source-note mt-2">适用于异常大额、上游拒退、临期、争议、拦截失败、损失责任不清或破例补偿。</p>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">最少必要事实与建议
        <textarea value={reason} onChange={e => setReason(e.target.value)} className={fieldCls + ' min-h-[80px]'} />
      </label>
      <ModalActions busy={busy} label="提交老板处理" onClick={send} disabled={!reason.trim()} />
    </ModalShell>
  )
}

function TemplateModal({ t, data, onClose, refresh, showToast }) {
  const [am, setAm] = useState(String(t?.am_hour ?? 10))
  const [pm, setPm] = useState(String(t?.pm_hour ?? 15))
  const [customer, setCustomer] = useState((t?.customer_hours || []).join(','))
  const [purchase, setPurchase] = useState((t?.purchase_hours || []).join(','))
  const [warning, setWarning] = useState(String(t?.deadline_warning_minutes ?? 60))
  const [interval, setIntervalDays] = useState(String(t?.maintenance_interval_days ?? 7))
  const [days, setDays] = useState((t?.startup_days || []).map(String))
  const [busy, setBusy] = useState(false)
  const send = async () => {
    setBusy(true)
    try {
      const nums = v => v.split(',').map(x => x.trim()).filter(Boolean).map(Number)
      await post('/business/templates', {
        am_hour: Number(am), pm_hour: Number(pm), customer_hours: nums(customer), purchase_hours: nums(purchase),
        deadline_warning_minutes: Number(warning), maintenance_interval_days: Number(interval), startup_days: days
      }, data.me.id)
      await refresh(true); showToast('经营模板已保存'); onClose()
    } catch (e) { showToast(e.message || '保存失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <ModalShell onClose={onClose} width={540} label="经营模板">
      <ModalHead eyebrow="后续任务生效" title="调整经营模板" onClose={onClose} />
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 mt-3">
        <label className="block text-[13px] font-semibold text-ink-2">上午逐店售后小时
          <input type="number" min="0" max="23" value={am} onChange={e => setAm(e.target.value)} className={fieldCls} />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">下午逐店复查小时
          <input type="number" min="0" max="23" value={pm} onChange={e => setPm(e.target.value)} className={fieldCls} />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">客服巡检小时，逗号分隔
          <input value={customer} onChange={e => setCustomer(e.target.value)} className={fieldCls} placeholder="如 10,15" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">统一拍单小时，逗号分隔
          <input value={purchase} onChange={e => setPurchase(e.target.value)} className={fieldCls} placeholder="如 11,16" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">提前多少分钟提示临期
          <input type="number" min="0" value={warning} onChange={e => setWarning(e.target.value)} className={fieldCls} />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2">长期维护间隔天数
          <input type="number" min="1" value={interval} onChange={e => setIntervalDays(e.target.value)} className={fieldCls} />
        </label>
      </div>
      {days.length > 0 && (
        <div className="mt-3">
          <p className="text-[13px] font-semibold text-ink-2 mb-1">新店启动期每日任务标题</p>
          {days.map((d, i) => (
            <label key={i} className="block text-[12px] text-muted mb-1">新店第 {i + 1} 天
              <input value={d} onChange={e => setDays(v => v.map((x, j) => j === i ? e.target.value : x))} className={fieldCls} />
            </label>
          ))}
        </div>
      )}
      <div className="flex justify-end mt-5">
        <button className="btn-primary text-sm" disabled={busy} onClick={send}>{busy ? '保存中…' : '保存后续模板'}</button>
      </div>
    </ModalShell>
  )
}

/* ── 逐店售后检查：完成（无新增 / 关联已有案件） ── */
function CheckRow({ ch, b, data, refresh, showToast }) {
  const [busy, setBusy] = useState(false)
  const shop = b.shops.find(x => x.id === ch.shop_id)
  const existing = (b.cases || []).filter(c => c.shop_id === ch.shop_id && c.status !== 'closed')
  const [caseId, setCaseId] = useState(existing[0]?.id || '')
  const done = async (body, msg) => {
    if (busy) return
    setBusy(true)
    try {
      await post('/business/checks/' + ch.task_id + '/complete', body, data.me.id)
      await refresh(true); showToast(msg)
    } catch (e) { showToast(e.message || '提交失败', 'error') }
    finally { setBusy(false) }
  }
  return (
    <div className="py-2.5 border-b border-line last:border-0 flex items-center gap-2 flex-wrap">
      <div className="flex-1 min-w-[180px]">
        <b className="text-[13px]">{shop ? shop.alias + ' ' + shop.name : ch.shop_id}</b>
        <p className="source-note">{ch.day} · {({ am: '上午', pm: '下午' })[ch.slot] || ch.slot}{ch.checked_at ? ' · 已检查 ' + dt(ch.checked_at) : ''}</p>
      </div>
      <button className="btn-primary text-sm" disabled={busy} onClick={() => done({ result: 'no_new' }, '检查已完成：无新增')}>完成：已检查、无新增</button>
      {existing.length > 0 && (
        <div className="flex items-center gap-1.5">
          <select value={caseId} onChange={e => setCaseId(e.target.value)} className="border border-line-strong rounded-[8px] px-2 py-1.5 text-[13px] bg-white">
            {existing.map(c => <option key={c.id} value={c.id}>{String(c.application_ref || '').slice(-6)} · {caseStateNames[c.status]}</option>)}
          </select>
          <button className="btn text-sm" disabled={busy || !caseId} onClick={() => done({ result: 'found', case_id: caseId }, '检查已完成，保留案件跟踪')}>保留该案件跟踪</button>
        </div>
      )}
    </div>
  )
}
