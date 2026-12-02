import { useState, useEffect, useCallback } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { dt } from '../lib/format.js'
import { api, post } from '../lib/api.js'
import ModalShell, { ModalHead } from '../components/ui/ModalShell.jsx'

// ── 选品库：1:1 移植自原版 selectionPage（收集/限售确认/领取/复制/店铺/上架/退回/店铺历史/统计）──
export default function Selection({ data, refresh, showToast }) {
  const boss = data.me.boss
  const [text, setText] = useState('')
  const [sel, setSel] = useState(null)
  const [modal, setModal] = useState(null) // {type:'confirm'|'reusable'|'shop'|'cancel'|'listed', ...}
  const load = useCallback(async () => {
    try { setSel(await api('/ops/selection')) }
    catch (e) { showToast(e.message || '选品数据加载失败', 'error') }
  }, []) // eslint-disable-line
  useEffect(() => { load() }, [load])

  const shopKey = 'ops_sel_shop_' + data.me.id
  const rememberedShop = () => { try { return localStorage.getItem(shopKey) || '' } catch (e) { return '' } }
  const shopName = id => { const x = (data.business?.shops || []).find(v => v.id === id); return x ? ((x.alias || '') + ' ' + (x.name || '')).trim() : '' }
  const person = id => id === data.me.id ? '本人'
    : (data.employees.find(e => e.id === id)?.name || data.employees.find(e => e.id === id)?.username || '员工')
  const act = async (fn, okText) => {
    try {
      const r = await fn()
      await load()
      if (okText) showToast(typeof okText === 'function' ? okText(r) : okText)
      return r
    } catch (e) { showToast(e.message || '操作失败', 'error'); return null }
  }

  const paste = async () => {
    try {
      if (!navigator.clipboard?.readText) throw new Error('当前浏览器不支持，请长按输入框粘贴')
      setText(await navigator.clipboard.readText())
    } catch (e) { showToast(e.message || '请长按输入框粘贴', 'error') }
  }

  const submit = async () => {
    try {
      const r = await post('/selection/submit', { text }, data.me.id)
      if (r.needs_confirm) {
        setModal({ type: 'confirm', restricted: r.restricted || [], text })
        return
      }
      setText('')
      showToast(typeof r.added === 'number' && typeof r.duplicates === 'number' && typeof r.ignored_links === 'number'
        ? ('新增 ' + r.added + ' 条，重复 ' + r.duplicates + ' 条，忽略非抖音或无效链接 ' + r.ignored_links + ' 条'
          + (r.unrecognized ? '；内容待识别' : '') + (r.restricted_count ? '；其中 ' + r.restricted_count + ' 条命中限售，已放入待确认面板' : ''))
        : (r.message || '已保存'))
      await load()
      if (r.reusable?.length) setModal({ type: 'reusable', items: r.reusable })
    } catch (e) { showToast(e.message, 'error') }
  }

  const claim = async () => {
    try {
      const r = await post('/selection/claim', {}, data.me.id)
      const sid = rememberedShop()
      let applied = ''
      if (sid) {
        try { await post('/selection/' + r.id + '/shop', { shop_id: sid }, data.me.id); applied = shopName(sid) } catch (e) { }
      }
      await load()
      showToast(sid
        ? ('已领取 ' + r.count + ' 条' + (applied ? '，默认店铺：' + applied : '；默认店铺已失效，请重新选店'))
        : ('已领取 ' + r.count + ' 条，复制后选一次店铺，以后自动沿用'))
    } catch (e) { showToast(e.message || '领取失败', 'error') }
  }
  const clearFlag = async itemId => { await act(() => post('/selection/clear-flag', { item_id: itemId }, data.me.id), '已放行') }
  const declineFlag = async itemId => { await act(() => post('/selection/flag-decline', { item_id: itemId }, data.me.id), '已记跳过') }
  const reuseItem = async itemId => { await act(() => post('/selection/reuse-item', { item_id: itemId }, data.me.id), '已安排重新领取') }
  const copyOne = async (item, b) => {
    try {
      await navigator.clipboard.writeText(item.url)
      await post('/selection/' + b.id + '/copied', {}, data.me.id)
      await load()
      if (b.shop_id) showToast('已复制。店铺：' + (shopName(b.shop_id) || '已确认店铺'))
      else setModal({ type: 'shop', batchId: b.id })
    } catch (e) { showToast(String(e.message).includes('Clipboard') ? '复制失败：浏览器剪贴板暂不可用，请手动复制链接' : (e.message || '复制失败，请检查浏览器权限'), 'error') }
  }
  const copyBatch = async b => {
    try {
      await navigator.clipboard.writeText(b.items.map(x => x.url).join('\n'))
      await post('/selection/' + b.id + '/copied', {}, data.me.id)
      await load()
      if (b.shop_id) showToast('已复制。店铺：' + (shopName(b.shop_id) || '已确认店铺'))
      else setModal({ type: 'shop', batchId: b.id })
    } catch (e) { showToast(String(e.message).includes('Clipboard') ? '复制失败：浏览器剪贴板暂不可用，请手动复制链接' : (e.message || '复制失败，请检查浏览器权限'), 'error') }
  }
  // 撤销（未复制）不带参数；退回（已复制）必须带 unused_confirmed:true 和原因
  const cancelBatch = async (batchId, body) => {
    const r = await act(() => post('/selection/' + batchId + '/cancel', body, data.me.id), body?.unused_confirmed ? '已退回' : '已撤销')
    if (r !== null) setModal(null)
  }
  const resolveIssue = async (itemId, action) => {
    await act(
      () => post('/selection/item/' + itemId + '/resolve-issue', { action }, data.me.id),
      action === 'delete' ? '已删除问题品' : '已放回选品库'
    )
  }
  const sendToLister = async b => {
    const items = (b.items || []).filter(it => !it.deleted_at)
    if (!items.length) { showToast('该批次没有可用链接', 'error'); return }
    const reqId = 'zq_' + Date.now() + '_' + Math.random().toString(36).slice(2, 7)
    const done = new Promise(resolve => {
      const timer = setTimeout(() => { window.removeEventListener('message', onMsg); resolve({ ok: false, error: '未检测到「展秋上货桥接」插件或本地上货助手未启动' }) }, 3000)
      const onMsg = ev => {
        if (ev.source !== window || !ev.data || ev.data.type !== 'ZHANQIU_LISTER_SEND_RESULT' || ev.data.reqId !== reqId) return
        clearTimeout(timer); window.removeEventListener('message', onMsg); resolve(ev.data)
      }
      window.addEventListener('message', onMsg)
    })
    window.postMessage({
      type: 'ZHANQIU_LISTER_SEND_BATCH',
      reqId,
      payload: {
        batch_id: b.id,
        shop_id: b.shop_id || '',
        shop_name: shopName(b.shop_id),
        items: items.map(it => ({
          id: it.id, url: it.url, title: it.title || '',
          price_cents: it.price_cents, price_max_cents: it.price_max_cents, sku_json: it.sku_json || ''
        }))
      }
    }, window.location.origin)
    const res = await done
    if (res && res.ok) {
      try { await post('/selection/' + b.id + '/copied', {}, data.me.id) } catch (e) {}
      showToast(res.message || ('已发送 ' + items.length + ' 条到本地上货助手'))
      await load()
    } else {
      showToast((res && res.error) || '发送失败，请确认插件和本地上货助手已启动', 'error')
    }
  }

  const available = sel?.available ?? 0
  const batches = sel?.batches || []
  const nowSec = data.server_time || Date.now() / 1000
  const isPending = x => !x.cancelled && !x.listed
  const openBatches = batches.filter(isPending)
  const hist = batches.filter(b => !b.cancelled && (boss || b.shop_id))

  return (
    <div>
      <div className="section-head flex justify-between items-center mb-4">
        <h2 className="text-xl font-extrabold before:content-['▍'] before:text-accent before:mr-1.5">收集与领取</h2>
        <button className="btn text-sm" onClick={load}>刷新</button>
      </div>
      <p className="source-note mb-4">手机粘贴抖音分享内容，电脑领取后复制。领取和复制不代表上架成功。每人只能领取自己收集的品；老板收集的品所有人可领。标题命中限售品牌时由录入人确认是否入库。</p>
      <label className="block text-[13px] font-semibold text-ink-2 mb-1">粘贴一条或多条抖音分享文字
        <textarea value={text} onChange={e => setText(e.target.value)} className="w-full border border-line-strong rounded-[10px] px-3 py-3 mt-2 min-h-[95px] text-base bg-white" />
      </label>
      <div className="flex gap-2 mt-2">
        <button className="btn text-sm" onClick={paste}>从剪贴板粘贴</button>
        <button className="btn-primary text-sm" onClick={submit}>保存选品</button>
      </div>

      {sel && (sel.flagged || []).length > 0 && (
        <FlaggedPanel fl={sel.flagged} boss={boss} onClear={clearFlag} onDecline={declineFlag} />
      )}

      {sel && (sel.issues || []).length > 0 && (
        <IssuesPanel items={sel.issues} onResolve={resolveIssue} />
      )}

      <section className="panel mt-5">
        <h3 className="font-bold">待领取 {available} 条</h3>
        <p className="source-note">{sel?.note || '领取和复制不代表实际上架成功；实际成功数待核验。'}</p>
        {sel?.totals && (
          <p className="text-[13px] text-ink-2 mt-1">累计新增 {sel.totals.collected} 条 · 有效领取 {sel.totals.claimed} 条 · 已记录上架 {sel.totals.listed || 0} 条 · 批次 {sel.totals.batches}</p>
        )}
        {sel?.totals && <StatsPanel sel={sel} data={data} person={person} />}
        {boss && sel && (sel.shops || []).length > 0 && (
          <details className="mt-2">
            <summary className="text-accent-ink text-[13px] cursor-pointer">已采集店铺汇总（{sel.shops.length} 家）</summary>
            <div className="mt-2 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
              {sel.shops.map(sp => (
                <div key={sp.shop_name} className="bg-surface-2 border border-line rounded-xl px-3 py-2 text-[13px]">
                  <b className="text-ink block truncate">{sp.shop_name}</b>
                  <span className="text-muted text-xs">已采 {sp.items} 条 · 最近 {dt(sp.last)}</span>
                </div>
              ))}
            </div>
          </details>
        )}
        {boss && sel && ((sel.ips || []).length > 0 || (sel.devices || []).length > 0) && (
          <CollectorAssignPanel sel={sel} data={data} onAssign={async (endpoint, payload) => {
            await act(() => post(endpoint, payload, data.me.id), '已更新采集归属')
          }} />
        )}
        {sel && (sel.pending || []).length > 0 && (
          <details className="mt-3">
            <summary className="text-accent-ink text-[13px] cursor-pointer">待识别内容 {sel.pending.length} 条</summary>
            {sel.pending.map(item => <p key={item.id || item.raw} className="source-note pl-3 py-0.5">{item.raw}</p>)}
          </details>
        )}
        {sel && (sel.overrides || []).length > 0 && (
          <details className="mt-2">
            <summary className="text-accent-ink text-[13px] cursor-pointer">已人工放行的提交 {sel.overrides.length} 条</summary>
            {sel.overrides.map(x => {
              let m = []; try { m = JSON.parse(x.matched) } catch (e) {}
              return <p key={x.id} className="source-note pl-3 py-0.5">{dt(x.created)} · 命中 {(m.map(h => h.brand).join('、')) || '?'} · {x.raw.slice(0, 70)}</p>
            })}
          </details>
        )}
        {sel && (sel.skips || []).length > 0 && (
          <details className="mt-2">
            <summary className="text-accent-ink text-[13px] cursor-pointer">因品牌限售跳过 {sel.skips.length} 条（未入库，已记录）</summary>
            {sel.skips.map(x => {
              let m = []; try { m = JSON.parse(x.matched) } catch (e) {}
              return <p key={x.id} className="source-note pl-3 py-0.5">{dt(x.created)} · 命中 {(m.map(h => h.brand).join('、')) || '?'}（{m[0]?.kind || ''}）· {x.raw.slice(0, 70)}</p>
            })}
          </details>
        )}
        {!boss && <button className="btn-primary text-sm mt-3" onClick={claim}>领取下一批（最多5条）</button>}
      </section>

      {!boss && openBatches.length > 0 && <h3 className="font-bold mt-6 mb-2">待处理批次</h3>}
      {!boss && openBatches.length > 0 && <Batch b={openBatches[0]} first boss={boss} copyOne={copyOne} copyBatch={copyBatch} sendToLister={sendToLister}
        reuseItem={reuseItem} clearFlag={clearFlag} openModal={setModal} cancelBatch={cancelBatch} nowSec={nowSec} />}
      {!boss && openBatches.length > 1 && (
        <details className="mt-2">
          <summary className="text-accent-ink text-[13px] cursor-pointer">另有 {openBatches.length - 1} 个未完成的批次</summary>
          {openBatches.slice(1).map(b => <Batch key={b.id} b={b} first={false} boss={boss} copyOne={copyOne} copyBatch={copyBatch} sendToLister={sendToLister}
            reuseItem={reuseItem} clearFlag={clearFlag} openModal={setModal} cancelBatch={cancelBatch} nowSec={nowSec} />)}
        </details>
      )}
      {!boss && sel && !openBatches.length && <p className="text-muted text-center py-4">暂无待处理批次</p>}

      {hist.length > 0 && (
        <section className="mt-6">
          <h3 className="font-bold mb-2">按店铺查看已用链接</h3>
          <ShopHistory hist={hist} data={data} />
        </section>
      )}

      <AnimatePresence>
        {modal?.type === 'confirm' && (
          <ConfirmRestrictedModal key="confirm" m={modal} uid={data.me.id} showToast={showToast}
            onClose={() => setModal(null)}
            onDone={async msg => { setModal(null); setText(''); showToast(msg); await load() }} />
        )}
        {modal?.type === 'reusable' && (
          <ReusableModal key="reusable" m={modal} onClose={() => setModal(null)} onReuse={reuseItem} />
        )}
        {modal?.type === 'shop' && (
          <ShopModal key="shop" data={data} showToast={showToast} onClose={() => setModal(null)} initial={rememberedShop()}
            onConfirm={async shopId => {
              const b = (sel?.batches || []).find(x => x.id === modal.batchId)
              if (!b) { setModal(null); return }
              const r = await act(() => post('/selection/' + b.id + '/shop', { shop_id: shopId }, data.me.id), '已确认店铺')
              if (r !== null) { try { localStorage.setItem(shopKey, shopId) } catch (e) {} setModal(null) }
            }} />
        )}
        {modal?.type === 'cancel' && (
          <CancelModal key="cancel" onClose={() => setModal(null)} onConfirm={reason => cancelBatch(modal.batchId, { unused_confirmed: true, reason })} />
        )}
        {modal?.type === 'listed' && (
          <ListedModal key="listed" onClose={() => setModal(null)}
            onConfirm={async () => {
              const b = (sel?.batches || []).find(x => x.id === modal.batchId)
              if (!b) { setModal(null); return }
              const r = await act(() => post('/selection/' + b.id + '/listed', {}, data.me.id), '已登记上架')
              if (r !== null) setModal(null)
            }} showToast={showToast} />
        )}
      </AnimatePresence>
    </div>
  )
}

/* ── 待确认入库（命中限售，放行后进入待领取池） ── */
function FlaggedPanel({ fl, boss, onClear, onDecline }) {
  return (
    <section className="panel mt-5">
      <h3 className="font-bold">待确认入库 · {fl.length} 条</h3>
      <p className="source-note">{boss ? '命中了品牌限售规则，员工当前领不到。确认没问题就放行。' : '这批品命中了品牌限售，暂时不能领取。你自己确认没问题后点放行即可。'}</p>
      {fl.map(f => {
        let brands = []; try { brands = JSON.parse(f.restricted_json || '[]') } catch (e) {}
        return (
          <div key={f.id} className="py-3 border-b border-line last:border-0">
            <p className="font-bold text-ink text-[14px]">{(f.title || '未识别标题').slice(0, 60)}</p>
            <p className="source-note">命中：{brands.map(h => h.brand + (h.kind ? '（' + h.kind + '）' : '')).join('、')}</p>
            {f.price_cents ? <p className="source-note">¥{(f.price_cents / 100).toFixed(2)}</p> : null}
            <p className="source-note truncate">{f.url}</p>
            <button className="btn-primary text-sm mt-2" onClick={() => onClear(f.id)}>确认可售，放进选品库</button>
            <button className="btn text-sm mt-2" onClick={() => onDecline(f.id)}>不能卖，记一条跳过</button>
          </div>
        )
      })}
    </section>
  )
}

/* ── 上货软件上报的问题品（员工或老板决定删除或放回） ── */
function IssuesPanel({ items, onResolve }) {
  return (
    <section className="panel mt-5 border border-[#f5c2c7] bg-[#fff8f8]">
      <h3 className="font-bold text-danger">问题品待处理 · {items.length} 条</h3>
      <p className="source-note">上货过程中由员工确认上报的问题商品，当前已移出可领取池。员工或老板可决定直接删除，或放回选品库。</p>
      {items.map(it => {
        let iss = {}; try { iss = JSON.parse(it.issue_json || '{}') } catch (e) {}
        return (
          <div key={it.id} className="py-3 border-b border-line last:border-0">
            <p className="font-bold text-ink text-[14px]">{(it.title || '未识别标题').slice(0, 80)}</p>
            <p className="text-[13px] text-danger font-semibold mt-1">问题点：{iss.reason || '未填原因'}{iss.detail ? ' · ' + iss.detail : ''}</p>
            <p className="source-note">上报人：{iss.reporter || '未知'} · {iss.created ? dt(iss.created) : ''}</p>
            <p className="source-note truncate">{it.url}</p>
            <div className="flex gap-2 flex-wrap mt-2">
              <button className="btn text-sm text-danger" onClick={() => onResolve(it.id, 'delete')}>确认删除</button>
              <button className="btn-primary text-sm" onClick={() => onResolve(it.id, 'restore')}>没问题，放回选品库</button>
            </div>
          </div>
        )
      })}
    </section>
  )
}

/* ── 按员工/日期/店铺的操作记录筛选 ── */
function StatsPanel({ sel, data, person }) {
  const [employee, setEmployee] = useState('')
  const [shop, setShop] = useState('')
  const [day, setDay] = useState('')
  const rows = (sel.stats || []).filter(x =>
    (!employee || String(x.employee_id) === employee) &&
    (!shop || x.shop_id === shop) &&
    (!day || x.date === day))
  const cls = 'border border-line-strong rounded-[8px] px-2 py-1.5 text-[13px] bg-white'
  return (
    <details className="mt-2">
      <summary className="text-accent-ink text-[13px] cursor-pointer">按员工、日期和店铺查看操作记录</summary>
      <div className="flex gap-2 flex-wrap mt-2">
        <select value={employee} onChange={e => setEmployee(e.target.value)} className={cls}>
          <option value="">全部员工</option>
          {data.employees.map(e => <option key={e.id} value={String(e.id)}>{e.name || e.username}</option>)}
        </select>
        <select value={shop} onChange={e => setShop(e.target.value)} className={cls}>
          <option value="">全部店铺</option>
          {data.shops.map(s => <option key={s.id} value={s.id}>{s.alias} {s.name}</option>)}
        </select>
        <input type="date" value={day} onChange={e => setDay(e.target.value)} className={cls} />
      </div>
      <div className="mt-2">
        {rows.map(x => {
          const name = x.shop_id ? (data.shops.find(s => s.id === x.shop_id)?.alias || '店铺') : '收集时未指定店铺'
          return <p key={x.date + '-' + x.employee_id + '-' + (x.shop_id || '')} className="source-note py-0.5">
            {x.date} · {person(x.employee_id)} · {name} · 新增 {x.added} · 重复 {x.duplicates} · 领取 {x.claimed} · 复制 {x.copied} · 批次 {x.batches}</p>
        })}
        {!rows.length && <p className="text-muted text-[13px] py-1">没有匹配的记录</p>}
      </div>
    </details>
  )
}

/* ── 批次卡片（员工视角） ── */
function Batch({ b, first, boss, copyOne, copyBatch, sendToLister, reuseItem, clearFlag, openModal, cancelBatch, nowSec }) {
  const [open, setOpen] = useState(!!first)
  const stateText = b.cancelled ? (b.expired ? '超时自动收回' : '已撤销')
    : b.listed ? '已上架 · 待平台核验'
      : b.shop_id ? '已确认店铺' : b.copied ? '已复制 · 待确认店铺' : '已领取 · 未复制'
  const fresh = (nowSec - b.created) < 86400
  return (
    <div className="mb-3">
      <button onClick={() => setOpen(!open)} className="w-full flex items-center gap-2 min-h-[44px] text-left font-bold text-ink-2 hover:text-ink">
        <span className="text-accent">{open ? '▾' : '▸'}</span>
        {dt(b.created)} · {b.items.length} 条
        <span className="ml-auto text-muted text-xs font-normal">{stateText}</span>
      </button>
      <AnimatePresence>
        {open && (
          <motion.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: 6 }} transition={{ duration: 0.18, ease: 'easeOut' }}
            className="border border-line rounded-xl p-4 mt-2 bg-surface-2">
            {b.cancelled && <p className="source-note mb-2">{b.expired ? '该批次已超时自动收回' : '该批次已撤销'}</p>}
            {b.listed && <p className="source-note mb-2">已登记上架，待平台核验。</p>}
            {!b.cancelled && !b.shop_id && b.copied && <p className="text-[13px] text-accent-deep bg-accent-bg border border-[#f3d9ae] rounded-lg p-2 mb-2">已复制，请确认店铺后开始上货</p>}
            {b.items.map(item => <Item key={item.id} item={item} b={b} boss={boss} copyOne={copyOne} reuseItem={reuseItem} clearFlag={clearFlag} />)}
            {!boss && !b.cancelled && (
              <div className="flex gap-2 flex-wrap mt-3">
                <button className="btn text-sm" onClick={() => copyBatch(b)}>复制本批链接</button>
                <button className="btn-primary text-sm" onClick={() => sendToLister(b)}>发送到上货助手</button>
                {b.copied && <>
                  {b.shop_id && !b.listed && <button className="btn-primary text-sm" onClick={() => openModal({ type: 'listed', batchId: b.id })}>这批已上架</button>}
                  <button className="btn text-sm" onClick={() => openModal({ type: 'shop', batchId: b.id })}>确认或更正店铺</button>
                  <button className="btn text-sm text-danger" onClick={() => openModal({ type: 'cancel', batchId: b.id })}>退回未使用批次</button>
                </>}
                {!b.copied && <button className="btn text-sm text-danger" onClick={() => cancelBatch(b.id, {})}>撤销未使用批次</button>}
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

/* ── 批次内单个商品 ── */
function Item({ item, b, boss, copyOne, reuseItem, clearFlag }) {
  let skus = []; try { skus = JSON.parse(item.sku_json || '[]') } catch (e) {}
  let rf = []; try { rf = JSON.parse(item.restricted_json || '[]') } catch (e) {}
  let meta = {}; try { meta = JSON.parse(item.meta_json || '{}') } catch (e) {}
  const prices = skus.map(x => x.price_cents).filter(x => typeof x === 'number')
  const low = prices.length ? Math.min(...prices) : item.price_cents
  const high = prices.length ? Math.max(...prices) : (item.price_max_cents || null)
  const sales = meta.sales ? ' · 销量 ' + meta.sales : ''
  const cost = low != null
    ? '¥' + (low / 100).toFixed(2) + (high && high !== low ? '–' + (high / 100).toFixed(2) : '') + (skus.length ? ' · ' + skus.length + ' 个规格' : '') + sales
    : '价格待采集'
  return (
    <div className="sel-item py-3 border-b border-line last:border-0">
      {item.title && <p className="font-semibold text-ink leading-relaxed">{item.title}</p>}
      <p className="text-[13px] text-muted mt-1">{cost}</p>
      {(() => {
        let iss = null; try { iss = item.issue_json ? JSON.parse(item.issue_json) : null } catch (e) {}
        return iss ? (
          <p className="mt-1"><span className="badge badge-red">已标问题：{iss.reason}{iss.detail ? '（' + iss.detail + '）' : ''}</span></p>
        ) : null
      })()}
      {rf.length > 0 && (
        <p className="mt-1 flex items-center gap-2 flex-wrap">
          <span className="badge badge-red">疑似限售：{rf.map(h => h.brand).join('、')}</span>
          {boss && <button className="text-accent-ink text-[13px] bg-transparent border-0" onClick={() => clearFlag(item.id)}>确认可售</button>}
        </p>
      )}
      {skus.length > 0 && (
        <details className="mt-1"><summary className="text-xs text-accent-ink cursor-pointer">规格明细</summary>
          {skus.map((sku, i) => <p key={i} className="text-xs text-muted pl-3 py-0.5">{(sku.spec || '默认') + ' · ' + (typeof sku.price_cents === 'number' ? '¥' + (sku.price_cents / 100).toFixed(2) : '未读到价')}</p>)}
        </details>
      )}
      {!boss && !b.cancelled && !b.listed && (
        <button className="text-accent-ink text-[13px] bg-transparent border-0 mt-1 px-0" title={item.url} onClick={() => copyOne(item, b)}>复制这条链接</button>
      )}
      {!boss && !b.cancelled && b.copied && b.shop_id && (
        <button className="text-accent-ink text-[13px] bg-transparent border-0 mt-1 px-0" title={item.url} onClick={() => reuseItem(item.id)}>再次安排此商品</button>
      )}
      {item.url && !boss && <p className="text-[11px] text-muted/60 truncate">{item.url}</p>}
    </div>
  )
}

/* ── 店铺 → 日期 → 链接 下钻 ── */
function ShopHistory({ hist, data }) {
  const nameOf = id => { const s = (data.shops || []).find(x => x.id === id); return s ? (s.alias + ' ' + s.name) : '其他店铺' }
  const dayKey = ts => { const d = new Date(ts * 1000); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0') }
  const flat = bs => { const seen = new Set(); const out = []; for (const b of bs) for (const it of (b.items || [])) { if (seen.has(it.id)) continue; seen.add(it.id); out.push(it) } return out }
  const groups = new Map()
  for (const b of hist) { const key = b.shop_id || ''; if (!groups.has(key)) groups.set(key, []); groups.get(key).push(b) }
  const today = dayKey(data.server_time || Date.now() / 1000)
  return (
    <div>
      {[...groups.keys()].sort((x, y) => (x ? nameOf(x) : 'zzz').localeCompare(y ? nameOf(y) : 'zzz', 'zh')).map(shopId => {
        const list = groups.get(shopId)
        const byDay = new Map()
        for (const b of list) { const k = dayKey(b.created); if (!byDay.has(k)) byDay.set(k, []); byDay.get(k).push(b) }
        const todayCount = flat(byDay.get(today) || []).length
        return (
          <details key={shopId || 'none'} className="border-b border-line py-1">
            <summary className="cursor-pointer flex items-center gap-2 min-h-[40px] font-bold text-ink-2 text-[14px]">
              <span className="text-accent">▸</span>
              {shopId ? nameOf(shopId) : '未确认店铺'}
              <span className="ml-auto text-muted text-xs font-normal">{todayCount ? '今日 ' + todayCount + ' 条' : '今日无记录'} · 近期 {flat(list).length} 条</span>
            </summary>
            {[...byDay.entries()].sort((m, n) => n[0].localeCompare(m[0])).map(([day, bs]) => {
              const items = flat(bs)
              return (
                <details key={day} className="pl-4 py-1 border-t border-line">
                  <summary className="cursor-pointer text-[13px] font-semibold text-ink-2 py-1">{day === today ? '今天 ' + day.slice(5) : day}<span className="ml-2 text-muted text-xs font-normal">{items.length} 条</span></summary>
                  {items.map(it => {
                    let skus = []; try { skus = JSON.parse(it.sku_json || '[]') } catch (e) {}
                    const prices = skus.map(x => x.price_cents).filter(x => typeof x === 'number')
                    const low = prices.length ? Math.min(...prices) : it.price_cents
                    const high = prices.length ? Math.max(...prices) : (it.price_max_cents || null)
                    const cost = low != null ? ('¥' + (low / 100).toFixed(2) + (high && high !== low ? '–' + (high / 100).toFixed(2) : '')) : '价格待采集'
                    return (
                      <div key={it.id} className="pl-3 py-1 border-t border-line">
                        <p className="text-[13px] text-ink-2">{it.title || '（未识别标题）'}</p>
                        <p className="source-note">{cost}</p>
                      </div>
                    )
                  })}
                </details>
              )
            })}
          </details>
        )
      })}
    </div>
  )
}

/* ── 弹窗：品牌限售确认 ── */
function ConfirmRestrictedModal({ m, uid, showToast, onClose, onDone }) {
  const brands = m.restricted.map(h => h.brand + '（' + h.kind + '）').join('、')
  return (
    <ModalShell onClose={onClose} width={560} label="品牌限售">
      <ModalHead eyebrow="品牌限售" title="请确认这个品是否可用" onClose={onClose} />
      <p className="text-[14px] text-ink-2 mt-4">标题命中限售品牌：{brands}</p>
      <p className="source-note mt-2">如果这个品实际不属于该品牌，或你的店铺类型允许销售，可以确认入库；确认会记录操作人和时间，老板可见。</p>
      <div className="flex gap-2 mt-5 justify-between flex-wrap">
        <button className="btn text-sm" onClick={async () => {
          try { const r = await post('/selection/submit', { text: m.text, decline_restricted: true }, uid); onDone(r.message || '已跳过') }
          catch (e) { showToast(e.message, 'error') }
        }}>不入库，记一条跳过</button>
        <button className="btn-primary text-sm" onClick={async () => {
          try { const r = await post('/selection/submit', { text: m.text, confirm_restricted: true }, uid); onDone(r.message || '已确认入库') }
          catch (e) { showToast(e.message, 'error') }
        }}>确认可以入库</button>
      </div>
    </ModalShell>
  )
}

/* ── 弹窗：重复链接再次安排 ── */
function ReusableModal({ m, onClose, onReuse }) {
  const [done, setDone] = useState({})
  return (
    <ModalShell onClose={onClose} width={560} label="重复链接">
      <ModalHead eyebrow="重复链接" title="这些链接之前已收集" onClose={onClose} />
      <p className="source-note mt-3">可再次安排到其他店铺。之前领取或复制不代表已经上架。</p>
      <div className="mt-3">
        {m.items.map(item => (
          <div key={item.id} className="py-2 border-b border-line last:border-0 flex items-center gap-2">
            <p className="source-note flex-1 truncate">{item.url}</p>
            {done[item.id]
              ? <span className="badge badge-green">已安排重新领取</span>
              : <button className="btn text-sm" onClick={async () => { await onReuse(item.id); setDone(s => ({ ...s, [item.id]: true })) }}>再次安排</button>}
          </div>
        ))}
      </div>
    </ModalShell>
  )
}

/* ── 弹窗：选择店铺 ── */
function ShopModal({ data, showToast, onClose, onConfirm, initial }) {
  const shops = (data.business?.shops || []).filter(s => s.enabled)
  const [target, setTarget] = useState(initial && shops.some(x => x.id === initial) ? initial : '')
  if (!shops.length) {
    return (
      <ModalShell onClose={onClose} width={480} label="选择店铺">
        <ModalHead eyebrow="选择店铺" title="这一批准备上到哪家店？" onClose={onClose} />
        <p className="text-muted text-[14px] mt-4">没有可操作的店铺，请联系老板。</p>
      </ModalShell>
    )
  }
  return (
    <ModalShell onClose={onClose} width={480} label="选择店铺">
      <ModalHead eyebrow="选择店铺" title="这一批准备上到哪家店？" onClose={onClose} />
      <label className="block text-[13px] font-semibold text-ink-2 mt-4">目标店铺
        <select value={target} onChange={e => setTarget(e.target.value)}
          className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-1 text-sm bg-white">
          <option value="">请选择</option>
          {shops.map(s => <option key={s.id} value={s.id}>{s.alias} {s.name}</option>)}
        </select>
      </label>
      <div className="flex justify-end mt-5">
        <button className="btn-primary text-sm" onClick={async () => {
          if (!target) { showToast('请选择店铺', 'error'); return }
          await onConfirm(target)
        }}>确认店铺</button>
      </div>
    </ModalShell>
  )
}

/* ── 弹窗：退回未使用批次 ── */
function CancelModal({ onClose, onConfirm }) {
  const [reason, setReason] = useState('')
  return (
    <ModalShell onClose={onClose} width={480} label="退回前确认">
      <ModalHead eyebrow="退回前确认" title="确认未用于上货" onClose={onClose} />
      <p className="source-note mt-3">链接已复制，请先核实这批没有用于上货，再退回。</p>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">退回原因
        <textarea value={reason} onChange={e => setReason(e.target.value)}
          className="w-full border border-line-strong rounded-[10px] px-3 py-2 mt-1 min-h-[70px] text-sm bg-white" />
      </label>
      <div className="flex justify-end mt-5">
        <button className="btn-primary text-sm" onClick={() => onConfirm(reason)}>确认未使用并退回</button>
      </div>
    </ModalShell>
  )
}

/* ── 弹窗：记录上架 ── */
function ListedModal({ showToast, onClose, onConfirm }) {
  return (
    <ModalShell onClose={onClose} width={480} label="记录上架">
      <ModalHead eyebrow="记录上架" title="确认这一批已用于上货" onClose={onClose} />
      <p className="source-note mt-3">登记后计入「已记录上架」。平台是否真正上架成功仍需人工核实。</p>
      <div className="flex justify-end mt-5">
        <button className="btn-primary text-sm" onClick={onConfirm}>确认这批已上架</button>
      </div>
    </ModalShell>
  )
}

/* ── 老板视角：采集手机 IP 与设备归属管理 ── */
function CollectorAssignPanel({ sel, data, onAssign }) {
  const options = [{ id: data.me.id, name: '老板（本人）' }, ...(data.employees || [])]
  const cls = 'border border-line-strong rounded-[8px] px-2 py-1 text-xs bg-white'
  return (
    <details className="mt-2">
      <summary className="text-accent-ink text-[13px] cursor-pointer">
        采集设备与手机归属管理（设备 {(sel.devices || []).length} · IP {(sel.ips || []).length}）
      </summary>
      <div className="mt-2 space-y-2">
        {(sel.devices || []).map(d => (
          <div key={d.key} className="flex flex-wrap items-center justify-between gap-2 bg-surface-2 border border-line rounded-xl px-3 py-2 text-xs">
            <div>
              <b className="text-ink">{d.device || '未命名设备'}</b>
              <span className="text-muted ml-2">已传 {d.items} 条 · 最近 {dt(d.last_seen)}</span>
            </div>
            <select value={d.employee_id || ''} onChange={e => e.target.value && onAssign('/selection/assign-device', { key: d.key, employee_id: Number(e.target.value) })} className={cls}>
              <option value="">未归属（默认记老板）</option>
              {options.map(o => <option key={o.id} value={o.id}>{o.name || o.username}</option>)}
            </select>
          </div>
        ))}
        {(sel.ips || []).map(ip => (
          <div key={ip.ip} className="flex flex-wrap items-center justify-between gap-2 bg-surface-2 border border-line rounded-xl px-3 py-2 text-xs">
            <div>
              <b className="text-ink">手机 IP：{ip.ip}</b>
              <span className="text-muted ml-2">最近 {dt(ip.last_seen)}</span>
            </div>
            <select value={ip.employee_id || ''} onChange={e => e.target.value && onAssign('/selection/assign-ip', { ip: ip.ip, employee_id: Number(e.target.value) })} className={cls}>
              <option value="">未归属</option>
              {options.map(o => <option key={o.id} value={o.id}>{o.name || o.username}</option>)}
            </select>
          </div>
        ))}
      </div>
    </details>
  )
}
