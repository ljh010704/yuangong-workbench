import { motion } from 'framer-motion'

// 统一弹窗外壳：遮罩 + 入场动效 + 圆角容器（视觉与既有弹窗一致，新弹窗一律使用）
export default function ModalShell({ onClose, children, width = 650, label }) {
  return (
    <motion.div className="fixed inset-0 z-50 grid place-items-center p-4" style={{ background: 'rgba(41,36,34,.35)', backdropFilter: 'blur(4px)' }}
      initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={onClose} role="dialog" aria-modal="true" aria-label={label}>
      <motion.div onClick={e => e.stopPropagation()} initial={{ y: 24, scale: 0.97 }} animate={{ y: 0, scale: 1 }} exit={{ y: 12, opacity: 0 }}
        transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
        className="bg-surface rounded-[22px] p-6 w-full max-h-[85dvh] overflow-auto shadow-[0_30px_80px_rgba(93,64,28,.22)]" style={{ maxWidth: width }}>
        {children}
      </motion.div>
    </motion.div>
  )
}

export function ModalHead({ eyebrow, title, onClose }) {
  return (
    <div className="flex items-start justify-between">
      <div><span className="eyebrow">{eyebrow}</span><h2 className="text-xl font-extrabold mt-1">{title}</h2></div>
      <button onClick={onClose} className="text-2xl leading-none bg-transparent border-0 text-muted" aria-label="关闭">×</button>
    </div>
  )
}
