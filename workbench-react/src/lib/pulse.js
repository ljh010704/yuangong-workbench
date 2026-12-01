import { useEffect, useRef } from 'react'
import { api, hasToken } from './api.js'

// ── pulse 心跳（1:1 语义移植）：15 秒拉一次，revision 变化触发回调 ──
// 原版机制：pulse 只回答「数据变没变」和「当前任务计时」，revision 变化才 refresh
export function usePulse({ onRevision, onClock, enabled = true }) {
  const revRef = useRef(null)
  const cbRef = useRef({})
  cbRef.current = { onRevision, onClock }
  useEffect(() => {
    if (!enabled || !hasToken()) return
    let stopped = false
    const tick = async () => {
      if (document.hidden) return
      try {
        const r = await api('/ops/pulse')
        if (stopped) return
        if (onClock && r.server_time) cbRef.current.onClock?.(r.server_time)
        if (r.revision != null && revRef.current != null && r.revision !== revRef.current) {
          cbRef.current.onRevision?.()
        }
        revRef.current = r.revision
      } catch (e) { /* 心跳失败静默，下次重试 */ }
    }
    tick()
    const timer = setInterval(tick, 15000)
    const onVis = () => { if (!document.hidden) tick() }
    document.addEventListener('visibilitychange', onVis)
    return () => { stopped = true; clearInterval(timer); document.removeEventListener('visibilitychange', onVis) }
  }, [enabled])
}
