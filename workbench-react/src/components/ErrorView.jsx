import { Component } from 'react'
import { motion } from 'framer-motion'
import { Compass, ShieldAlert, RefreshCw, Home } from 'lucide-react'

export function StatusErrorPage({ code = '404', title, subtitle, onHome, onRetry }) {
  const is404 = String(code) === '404'
  const Icon = is404 ? Compass : ShieldAlert
  return (
    <div className="min-h-[68vh] grid place-items-center p-4">
      <motion.div
        initial={{ opacity: 0, y: 18, scale: 0.97 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        transition={{ duration: 0.36, ease: [0.22, 1, 0.36, 1] }}
        className="card max-w-[460px] w-full text-center px-7 py-9"
      >
        <div className="w-12 h-12 rounded-2xl mx-auto grid place-items-center bg-gradient-to-br from-[#f59e0b] to-[#c2410c] text-white text-2xl font-extrabold shadow-[0_8px_22px_rgba(194,65,12,.32)] mb-4">
          秋
        </div>
        <div className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full bg-accent-bg text-accent-ink text-xs font-bold mb-3">
          <Icon className="w-3.5 h-3.5" />展秋运营工作台 · {code}
        </div>
        <div className="text-5xl font-extrabold tracking-tight text-ink tabular-nums">{code}</div>
        <h2 className="text-xl font-extrabold text-ink mt-3">{title || (is404 ? '这个页面走丢了' : '页面开了一点小差')}</h2>
        <p className="text-sm text-muted mt-2 leading-relaxed">
          {subtitle || (is404 ? '你访问的视图或地址不存在，可能已被移动或拼写有误。' : '请刷新页面重试；已填写的草稿已保存在本地，不会丢失。')}
        </p>
        <div className="flex flex-wrap items-center justify-center gap-2.5 mt-6">
          {onHome && (
            <button onClick={onHome} className="btn-primary text-sm">
              <Home className="w-4 h-4" />返回工作台首页
            </button>
          )}
          {onRetry && (
            <button onClick={onRetry} className="btn text-sm">
              <RefreshCw className="w-4 h-4" />重新加载
            </button>
          )}
        </div>
      </motion.div>
    </div>
  )
}

export class ErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { hasError: false }
  }
  static getDerivedStateFromError() {
    return { hasError: true }
  }
  render() {
    if (this.state.hasError) {
      return (
        <div className="min-h-dvh grid place-items-center p-4">
          <StatusErrorPage
            code="500"
            title="工作台界面临时异常"
            subtitle="可能是网络波动或缓存版本更新导致，点击下方重新加载即可恢复。"
            onHome={() => { window.location.href = '/workbench' }}
            onRetry={() => window.location.reload()}
          />
        </div>
      )
    }
    return this.props.children
  }
}
