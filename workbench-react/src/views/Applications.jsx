import { useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { dt } from '../lib/format.js'
import { api, post } from '../lib/api.js'
import ImageEvidencePicker from '../components/ImageEvidencePicker.jsx'

// ── 员工申请：员工发起（7字段表单）/ 老板审批决策（批准生成执行任务+执行员工+要求） ──
export default function Applications({ data, refresh, showToast }) {
  const boss = data.me.boss
  const [formOpen, setFormOpen] = useState(false)
  const apps = (data.applications || []).slice().sort((a, b) => (a.state === 'pending' ? 0 : 1) - (b.state === 'pending' ? 0 : 1) || b.created - a.created)

  return (
    <div>
      <div className="section-head flex justify-between items-center mb-4">
        <h2 className="text-xl font-extrabold before:content-['▍'] before:text-accent before:mr-1.5">{boss ? '员工申请' : '我的申请'}</h2>
        {!boss && <button className="btn-primary" onClick={() => setFormOpen(true)}>发起申请</button>}
      </div>
      <p className="source-note mb-4">{boss ? '老板批准后还需员工执行并提交验收。推广建议不授予广告操作权限。' : '老板批准后还需员工执行并提交验收。推广建议不授予广告操作权限。'}</p>
      {apps.length === 0 && <div className="empty py-10 text-center border border-dashed border-line-strong rounded-2xl text-muted">{boss ? '暂无员工申请。' : '暂无我的申请。点「发起申请」提交。'}</div>}
      <div className="space-y-4">
        {apps.map(a => <ApplicationCard key={a.id} a={a} data={data} refresh={refresh} showToast={showToast} />)}
      </div>
      <AnimatePresence>
        {formOpen && (
          <ApplicationForm data={data} onClose={() => setFormOpen(false)} refresh={refresh} showToast={showToast} />
        )}
      </AnimatePresence>
    </div>
  )
}

function ApplicationCard({ a, data, refresh, showToast }) {
  const boss = data.me.boss
  const [decOpen, setDecOpen] = useState(false)
  const stateMap = { pending: '待老板审批', returned: '退回补充', rejected: '已驳回', executing: '待执行或验收', completed: '已验收完成' }
  const badgeCls = a.state === 'pending' ? 'badge-orange' : a.state === 'completed' ? 'badge-green' : a.state === 'returned' || a.state === 'rejected' ? 'badge-red' : ''
  return (
    <article className="card rounded-lg p-5">
      <div className="flex items-center gap-2 flex-wrap">
        <span className="text-accent-ink text-xs font-bold">{a.category}</span>
        <span className={'badge ' + badgeCls}>{stateMap[a.state] || a.state}</span>
        <small className="text-muted text-xs ml-auto">{dt(a.created)}</small>
      </div>
      <h3 className="font-bold mt-2 leading-relaxed">{a.description}</h3>
      <small className="text-muted text-xs block mt-1">申请编号：{a.reference || '无'}</small>
      {a.images?.length > 0 && (
        <div className="flex flex-wrap gap-2 mt-2">
          {a.images.map(img => <ApplicationImage key={img} a={a} id={img} />)}
        </div>
      )}
      {a.decision && <p className="note bg-accent-bg border border-[#f3d9ae] rounded-xl p-2.5 text-[13px] text-accent-deep mt-2">老板处理：{a.decision}</p>}
      {boss && a.state === 'pending' && (
        <>
          <button className="btn-primary text-sm mt-3" onClick={() => setDecOpen(true)}>处理申请</button>
          <AnimatePresence>
            {decOpen && (
              <DecisionModal a={a} data={data} onClose={() => setDecOpen(false)} refresh={refresh} showToast={showToast} />
            )}
          </AnimatePresence>
        </>
      )}
      {!boss && a.state === 'returned' && (
        <p className="text-[13px] text-warning mt-2">已退回补充，请修改后重新提交。</p>
      )}
    </article>
  )
}

function ApplicationImage({ a, id }) {
  const [src, setSrc] = useState('')
  const [failed, setFailed] = useState(false)
  if (!src && !failed) {
    api('/ops/applications/' + a.id + '/images/' + id)
      .then(p => setSrc('data:' + p.mime + ';base64,' + p.base64))
      .catch(() => setFailed(true))
  }
  if (failed) return <span className="text-muted text-xs">图片加载失败</span>
  return src
    ? <img src={src} alt="申请附图" className="discussion-image h-20 rounded-lg border border-line cursor-zoom-in" onClick={() => window.open(src, '_blank')} />
    : <div className="h-20 w-28 rounded-lg border border-line bg-surface-2 grid place-items-center text-muted text-xs">加载中…</div>
}

function DecisionModal({ a, data, onClose, refresh, showToast }) {
  const [decision, setDecision] = useState('approve')
  const [executor, setExecutor] = useState('')
  const [requirement, setRequirement] = useState('')
  const [opinion, setOpinion] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (busy) return
    if (decision === 'approve' && !executor) { showToast('请选择已配置的员工', 'error'); return }
    if (decision === 'approve' && !requirement.trim()) { showToast('请填写最终执行要求', 'error'); return }
    setBusy(true)
    try {
      await post('/applications/' + a.id + '/decision', {
        action: decision, executor_employee_id: decision === 'approve' ? Number(executor) : undefined,
        requirement: decision === 'approve' ? requirement : undefined, opinion
      }, data.me.id)
      onClose(); showToast('已保存审批结果'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }
  return (
    <motion.div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
      <motion.div onClick={e => e.stopPropagation()} initial={{ y: 24, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 12, opacity: 0 }} transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
        className="bg-surface rounded-[22px] p-6 w-full max-w-[650px] max-h-[85dvh] overflow-auto shadow-[0_30px_80px_rgba(93,64,28,.22)]">
        <div className="flex items-start justify-between">
          <div><span className="eyebrow">处理员工申请</span><h2 className="text-xl font-extrabold mt-1">{a.category}</h2></div>
          <button onClick={onClose} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
        </div>
        <p className="text-ink-2 text-[13px] mt-2">{a.description}</p>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">处理方式
          <select value={decision} onChange={e => setDecision(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
            <option value="approve">批准并生成执行任务</option>
            <option value="return">退回补充</option>
            <option value="reject">驳回</option>
          </select>
        </label>
        {decision === 'approve' && (
          <>
            <label className="block text-[13px] font-semibold text-ink-2 mt-4">执行员工（批准时）
              <select value={executor} onChange={e => setExecutor(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
                <option value="">请选择</option>
                {data.employees.map(e => <option key={e.id} value={e.id}>{e.name || e.username}</option>)}
              </select>
            </label>
            <label className="block text-[13px] font-semibold text-ink-2 mt-4">最终执行要求（批准时填写）
              <textarea value={requirement} onChange={e => setRequirement(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[80px] text-base bg-white" />
            </label>
          </>
        )}
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">处理意见
          <textarea value={opinion} onChange={e => setOpinion(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[70px] text-base bg-white" />
        </label>
        <div className="flex justify-end mt-5"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '提交中…' : '确认处理'}</button></div>
      </motion.div>
    </motion.div>
  )
}

function ApplicationForm({ data, onClose, refresh, showToast }) {
  const [shop, setShop] = useState(data.shops[0]?.id || '')
  const [category, setCategory] = useState('补货建议')
  const [description, setDescription] = useState('')
  const [reference, setReference] = useState('')
  const [plan, setPlan] = useState('')
  const [entries, setEntries] = useState([])
  const [busy, setBusy] = useState(false)
  const submit = async () => {
    if (busy) return
    if (!description.trim()) { showToast('请填写简短说明', 'error'); return }
    setBusy(true)
    try {
      const images = await Promise.all(entries.filter(x => x.file).map(({ file }) => new Promise((resolve, reject) => {
        const r = new FileReader()
        r.onload = () => resolve({ mime: file.type, base64: String(r.result).split(',')[1] })
        r.onerror = () => reject(new Error('读取截图失败'))
        r.readAsDataURL(file)
      })))
      await post('/applications/create', { shop_id: shop, category, description, reference: reference || '', suggestion: plan || '', images }, data.me.id)
      onClose(); showToast('申请已提交'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }
  return (
    <motion.div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }} initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose}>
      <motion.div onClick={e => e.stopPropagation()} initial={{ y: 24, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 12, opacity: 0 }} transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
        className="bg-surface rounded-[22px] p-6 w-full max-w-[650px] max-h-[85dvh] overflow-auto shadow-[0_30px_80px_rgba(93,64,28,.22)]">
        <div className="flex items-start justify-between">
          <div><span className="eyebrow">员工申请</span><h2 className="text-xl font-extrabold mt-1">发起申请</h2></div>
          <button onClick={onClose} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
        </div>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">店铺
          <select value={shop} onChange={e => setShop(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
            {data.shops.map(s => <option key={s.id} value={s.id}>{s.alias} {s.name}</option>)}
          </select>
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">申请类型
          <select value={category} onChange={e => setCategory(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
            <option>补货建议</option><option>推广建议</option><option>无法解决</option><option>其他</option>
          </select>
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">简短说明
          <textarea value={description} onChange={e => setDescription(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[70px] text-base bg-white" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">商品或订单编号（选填）
          <input value={reference} onChange={e => setReference(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
        </label>
        <label className="block text-[13px] font-semibold text-ink-2 mt-4">建议方案（选填）
          <textarea value={plan} onChange={e => setPlan(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[70px] text-base bg-white" />
        </label>
        <ImageEvidencePicker entries={entries} onChange={setEntries} label="相关截图（选填）" hint="货架、商品页或数据页截图；最多4张，总计2MB。" />
        <div className="flex justify-end mt-5"><button onClick={submit} disabled={busy} className="btn-primary">{busy ? '提交中…' : '提交申请'}</button></div>
      </motion.div>
    </motion.div>
  )
}
