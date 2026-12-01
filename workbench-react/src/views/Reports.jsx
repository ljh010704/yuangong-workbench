import { useState, useEffect } from 'react'
import { motion } from 'framer-motion'
import { duration } from '../lib/format.js'
import { api } from '../lib/api.js'

// ── 自动工作日报：区间 tab + 统计卡 + 趋势条 + 明细表（员工端隐藏老板域经营数据） ──
export default function Reports({ data }) {
  const boss = data.me.boss
  const [days, setDays] = useState(7)
  const [report, setReport] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [loaded, setLoaded] = useState(false)

  const load = async d => {
    setDays(d); setLoading(true); setError(null)
    try {
      const r = await api('/ops/reports?days=' + d)
      setReport(r); setLoaded(true)
    } catch (e) { setError(e.message) } finally { setLoading(false) }
  }
  useEffect(() => { load(days) }, [])

  const total = report?.daily?.reduce((a, d) => { for (const k of ['submitted', 'approved', 'paused', 'problems', 'processing_seconds']) a[k] = (a[k] || 0) + d[k]; return a }, {}) || {}
  const maxSubmitted = Math.max(1, ...(report?.daily || []).map(d => d.submitted))

  return (
    <div>
      <div className="section-head flex justify-between items-center mb-4">
        <h2 className="text-xl font-extrabold before:content-['▍'] before:text-accent before:mr-1.5">日报自动生成，不用重复填报</h2>
        <span className="text-xs text-muted">表格里的 0 表示该区间没有对应登记，不代表系统异常</span>
      </div>
      <div className="tabs flex gap-2 mb-4">
        {[1, 7, 14, 30].map(d => (
          <button key={d} onClick={() => load(d)} className={'px-3 py-2 rounded-xl text-sm font-semibold border transition-colors duration-200 ' + (days === d ? 'bg-accent-bg border-[#f3d9ae] text-accent-ink' : 'bg-surface border-line text-ink-2')}>
            {d === 1 ? '今天' : d + '天'}
          </button>
        ))}
      </div>
      {loading && <LoadingSkeleton />}
      {error && <div className="empty py-8 text-center border border-dashed border-line-strong rounded-2xl text-muted">{error} <button className="btn text-sm ml-2" onClick={() => load(days)}>重试</button></div>}
      {!loading && report && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-6">
            {[['提交任务', total.submitted], ['老板通过', total.approved], ['暂缓次数', total.paused], ['求助/异常', total.problems]].map(([label, v]) => (
              <motion.div key={label} initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }} className="card p-5 rounded-lg">
                <small className="text-xs text-muted">{label}</small>
                <strong className="block text-[30px] font-extrabold text-accent-ink tabular-nums tracking-tight">{v ?? 0}</strong>
              </motion.div>
            ))}
          </div>
          <section className="panel p-5 rounded-lg mb-5">
            <h3 className="font-bold mb-4">每日提交变化</h3>
            <div className="flex items-end gap-2 h-[130px]">
              {(report.daily || []).map(d => (
                <motion.div key={d.date} initial={{ height: 4 }} animate={{ height: Math.max(4, (d.submitted / maxSubmitted) * 110) }} transition={{ duration: 0.5, ease: 'easeOut' }}
                  className="flex-1 bg-accent rounded-t-md min-w-[8px]" title={d.date + '：提交 ' + d.submitted + '，验收 ' + d.approved} />
              ))}
            </div>
          </section>
          <section className="panel p-5 rounded-lg overflow-auto">
            <h3 className="font-bold mb-3">提交明细</h3>
            <table className="w-full text-[13px]">
              <thead><tr className="text-left text-muted border-b border-line-strong">
                <th className="py-2 pr-4 font-semibold">日期</th><th className="py-2 pr-4 font-semibold">提交</th><th className="py-2 pr-4 font-semibold">验收</th><th className="py-2 pr-4 font-semibold">暂缓</th><th className="py-2 pr-4 font-semibold">异常/求助</th><th className="py-2 font-semibold">工作台计时</th>
              </tr></thead>
              <tbody>
                {(report.daily || []).map(d => (
                  <tr key={d.date} className="border-b border-line last:border-0">
                    <td className="py-2.5 pr-4">{d.date}</td><td className="py-2.5 pr-4">{d.submitted}</td><td className="py-2.5 pr-4">{d.approved}</td><td className="py-2.5 pr-4">{d.paused}</td><td className="py-2.5 pr-4">{d.problems}</td><td className="py-2.5">{duration(d.processing_seconds)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="source-note mt-3">工作台有效计时 {duration(total.processing_seconds || 0)}{report.ack_average_seconds != null && ' · 平均确认耗时 ' + duration(report.ack_average_seconds)}</p>
          </section>
          {!loaded && null}
        </>
      )}
      {!loading && !report && !error && <div className="empty py-10 text-center border border-dashed border-line-strong rounded-2xl text-muted">选择区间后加载</div>}
    </div>
  )
}

function LoadingSkeleton() {
  return (
    <div className="space-y-3">
      {[0, 1, 2].map(i => <div key={i} className="h-[64px] rounded-xl bg-[#eceff7] animate-pulse" style={{ animationDelay: i * 0.15 + 's' }} />)}
    </div>
  )
}

