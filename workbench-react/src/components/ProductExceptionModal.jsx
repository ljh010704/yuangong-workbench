import { useState } from 'react'
import { post } from '../lib/api.js'
import ModalShell, { ModalHead } from './ui/ModalShell.jsx'
import ImageEvidencePicker from './ImageEvidencePicker.jsx'
import { persistEvidence, evidenceIds } from '../lib/images.js'

// 商品异常独立申报（kind=3/7 专属，移植原版 productExceptionModal）
// 提交后生成独立审批事项，当前巡检可继续，不阻塞单任务流
export default function ProductExceptionModal({ task, data, presetKind, onClose, refresh, showToast }) {
  const [shop, setShop] = useState('')
  const [kind, setKind] = useState(presetKind || 'low_profit')
  const [sku, setSku] = useState('')
  const [note, setNote] = useState('')
  const [money, setMoney] = useState({ paid: '', purchase: '', known_fees: '', reported_profit: '', suggested_price: '' })
  const [entries, setEntries] = useState([])
  const [busy, setBusy] = useState(false)
  const needsMoney = kind !== 'presale'
  const moneyLabels = { paid: '买家实付', purchase: '采购价格', known_fees: '已知必要费用（未知留空）', reported_profit: '报表利润（未知留空）', suggested_price: '建议售价' }

  const submit = async () => {
    if (busy) return
    if (!shop) { showToast('请选择涉及店铺', 'error'); return }
    if (!sku.trim()) { showToast('请填写商品ID（SKU）', 'error'); return }
    setBusy(true)
    try {
      const persisted = await persistEvidence(entries, task.id, data.me.id)
      const payload = {
        task_id: task.id, shop_id: shop, kind, sku: sku.trim(), note,
        evidence_ids: evidenceIds(persisted)
      }
      if (needsMoney) {
        for (const [k, label] of Object.entries(moneyLabels)) {
          if (k === 'paid' || k === 'purchase' || k === 'suggested_price') {
            if (money[k] === '') throw new Error('请填写' + label + '；确实未知先向平台核实')
            payload[k] = Number(money[k])
          } else if (money[k] !== '') payload[k] = Number(money[k])
        }
      }
      const r = await post('/v4/product-exceptions', payload, data.me.id)
      onClose(); showToast(r.message || '已提交独立商品异常，当前巡检可继续'); await refresh(true)
    } catch (e) { showToast(e.message, 'error') } finally { setBusy(false) }
  }

  return (
    <ModalShell onClose={onClose} label="申报商品异常">
      <ModalHead eyebrow="商品异常 · 独立跟进" title="申报商品异常（不阻塞当前巡检）" onClose={onClose} />
      <p className="text-muted text-[13px] mt-2">{task.title}</p>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">涉及店铺
        <select value={shop} onChange={e => setShop(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
          <option value="">请选择</option>
          {(task.shop_ids || []).map(id => {
            const s = data.shops.find(x => x.id === id)
            return <option key={id} value={id}>{(s?.alias || '') + ' ' + (s?.name || '')}</option>
          })}
        </select>
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">异常类型
        <select value={kind} onChange={e => setKind(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white">
          <option value="low_profit">利润低于预期</option>
          <option value="price_change">货源价格调整</option>
          <option value="presale">预售商品异常</option>
        </select>
      </label>
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">商品ID（SKU，必填）
        <input value={sku} onChange={e => setSku(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 text-base bg-white" />
      </label>
      {needsMoney && (
        <div className="mt-4 bg-surface-2 border border-line rounded-xl p-4 grid grid-cols-2 gap-3">
          {Object.entries(moneyLabels).map(([k, label]) => (
            <label key={k} className="block text-[13px] font-semibold text-ink-2">
              {label}
              <input type="number" step="0.01" min="0" placeholder={k.includes('known') || k.includes('reported') ? '未知留空' : ''}
                value={money[k]} onChange={e => setMoney(m => ({ ...m, [k]: e.target.value }))}
                className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-base bg-white" />
            </label>
          ))}
          <p className="source-note col-span-2 m-0">金额以平台/货源页实际显示为准；未核实的留空，不猜测。</p>
        </div>
      )}
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">情况说明
        <textarea value={note} onChange={e => setNote(e.target.value)} maxLength={1000}
          className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[80px] text-base bg-white" />
      </label>
      <ImageEvidencePicker entries={entries} onChange={setEntries} taskId={task.id} label="相关截图（选填）" hint="商品页、货源页或订单页截图；最多4张，总计2MB。" />
      <p className="source-note mt-2">提交后老板会单独处理这件商品，本次巡检任务不受影响。</p>
      <div className="flex justify-end mt-4">
        <button onClick={submit} disabled={busy} className="btn-primary">{busy ? '提交中…' : '提交申报'}</button>
      </div>
    </ModalShell>
  )
}
