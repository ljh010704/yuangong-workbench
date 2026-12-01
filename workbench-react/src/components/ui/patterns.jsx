import { useEffect, useRef, useState } from 'react'
import { animate, motion, useMotionValue, useTransform } from 'framer-motion'

// ── Rolling Number（Cult UI 模式）：数字弹簧滚动，防布局抖动 ──
export function RollingNumber({ value, className = '' }) {
  const mv = useMotionValue(0)
  const rounded = useTransform(mv, v => Math.round(v).toLocaleString('zh-CN'))
  useEffect(() => {
    const controls = animate(mv, value, { duration: 0.6, ease: [0.16, 1, 0.3, 1] })
    return controls.stop
  }, [value, mv])
  return <motion.span className={'tabular-nums ' + className}>{rounded}</motion.span>
}

// ── Card Spotlight（Aceternity 模式）：鼠标跟随琥珀光斑（rAF 节流） ──
export function SpotlightCard({ children, className = '', radius = 350, color = 'rgba(217,119,6,.10)' }) {
  const ref = useRef(null)
  const frame = useRef(0)
  const latest = useRef({ x: -radius, y: -radius })
  const [pos, setPos] = useState({ x: -radius, y: -radius })
  const onMouseMove = e => {
    const rect = ref.current?.getBoundingClientRect()
    if (!rect) return
    latest.current = { x: e.clientX - rect.left, y: e.clientY - rect.top }
    if (frame.current) return
    frame.current = requestAnimationFrame(() => { frame.current = 0; setPos(latest.current) })
  }
  useEffect(() => () => cancelAnimationFrame(frame.current), [])
  return (
    <div ref={ref} onMouseMove={onMouseMove}
      className={'relative overflow-hidden rounded-lg border border-line bg-surface p-5 shadow-soft ' + className}>
      <div className="pointer-events-none absolute inset-0 transition-opacity duration-300"
        style={{ background: `radial-gradient(${radius}px circle at ${pos.x}px ${pos.y}px, ${color}, transparent 80%)` }} />
      <div className="relative z-10">{children}</div>
    </div>
  )
}

// ── Border Beam（Cult UI 模式）：边缘流动光束（用于警示/紧急卡） ──
export function BorderBeam({ children, className = '', color = 'rgba(217,45,32,.18)' }) {
  return (
    <div className={'relative overflow-hidden rounded-xl ' + className}>
      <div className="pointer-events-none absolute inset-0 rounded-[inherit] border-beam-host"
        style={{ '--beam-color': color }} />
      <div className="relative z-10">{children}</div>
    </div>
  )
}

// ── Timeline（Aceternity 模式）：光束竖线 + 圆点条目 ──
export function Timeline({ events, renderEntry }) {
  return (
    <div className="relative">
      <div className="absolute left-0 top-0 bottom-0 w-0.5 rounded-full"
        style={{ background: 'linear-gradient(180deg, var(--accent) 0%, var(--line) 100%)' }} />
      <div className="space-y-4 pl-5">
        {events.map((e, i) => (
          <motion.div key={i} initial={{ opacity: 0, x: -8 }} animate={{ opacity: 1, x: 0 }}
            transition={{ delay: i * 0.05, duration: 0.25, ease: 'easeOut' }}
            className="relative">
            <span className="absolute -left-[26px] top-1 w-2 h-2 rounded-full bg-accent ring-4 ring-accent/15" />
            {renderEntry(e)}
          </motion.div>
        ))}
      </div>
    </div>
  )
}
