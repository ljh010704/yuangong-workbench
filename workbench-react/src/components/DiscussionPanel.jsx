import { useEffect, useRef, useState } from 'react'
import { api, post } from '../lib/api.js'
import { dt } from '../lib/format.js'
import ImageEvidencePicker from './ImageEvidencePicker.jsx'

// 任务图文交流（移植原版 discussionModal）：文字 + 截图双向沟通，双方可见
export default function DiscussionPanel({ task, userId, showToast, compact = false }) {
  const [messages, setMessages] = useState(null)
  const [text, setText] = useState('')
  const [entries, setEntries] = useState([])
  const [busy, setBusy] = useState(false)
  const bottom = useRef(null)
  const load = () => {
    api('/ops/tasks/' + task.id + '/discussion')
      .then(r => setMessages(r.messages))
      .catch(() => setMessages([]))
  }
  useEffect(load, [task.id])
  useEffect(() => { if (bottom.current) bottom.current.scrollIntoView({ block: 'nearest' }) }, [messages])

  const send = async () => {
    if (busy) return
    if (!text.trim() && entries.length === 0) return
    setBusy(true)
    try {
      // 交流截图随消息直接发送，无需预持久化（evidence 才需要先落库拿 id）
      const images = await Promise.all(entries.filter(x => x.file).map(({ file }) => new Promise((resolve, reject) => {
        const r = new FileReader()
        r.onload = () => resolve({ mime: file.type, base64: String(r.result).split(',')[1] })
        r.onerror = () => reject(new Error('读取截图失败'))
        r.readAsDataURL(file)
      })))
      await post('/tasks/' + task.id + '/discussion', { text: text.trim(), images }, userId)
      for (const e of entries) if (e.previewUrl) URL.revokeObjectURL(e.previewUrl)
      setText(''); setEntries([]); load()
    } catch (e) { showToast?.(e.message, 'error') } finally { setBusy(false) }
  }

  return (
    <div className={compact ? '' : 'mt-4'}>
      <div className="bg-surface-2 border border-line rounded-xl p-3 max-h-[45dvh] overflow-auto space-y-3" aria-label="图文交流记录">
        {messages === null && <p className="text-muted text-[13px]">正在载入交流记录…</p>}
        {messages?.length === 0 && <p className="text-muted text-[13px]">还没有交流记录；有问题或截图可以直接发在这里，双方都能看到。</p>}
        {messages?.map(m => (
          <div key={m.id} className="text-[13px]">
            <p className="m-0 text-muted text-xs">{m.actor_role} · {dt(m.created, 'full')}</p>
            {m.text && <p className="m-0 text-ink-2 whitespace-pre-wrap mt-0.5">{m.text}</p>}
            {m.images.length > 0 && (
              <div className="flex flex-wrap gap-2 mt-1.5">
                {m.images.map(img => <DiscussionImage key={img.id} taskId={task.id} image={img} />)}
              </div>
            )}
          </div>
        ))}
        <div ref={bottom} />
      </div>
      <label className="block text-[13px] font-semibold text-ink-2 mt-3">发送内容（文字或截图，双方可见）
        <textarea value={text} onChange={e => setText(e.target.value)} maxLength={5000} placeholder="说明情况、补充截图…"
          className="w-full border border-line-strong rounded-[10px] px-3 py-2.5 mt-2 min-h-[70px] text-base bg-white" />
      </label>
      <ImageEvidencePicker entries={entries} onChange={setEntries} taskId={task.id} label="添加截图（选填）" />
      <div className="flex justify-end mt-3">
        <button onClick={send} disabled={busy || (!text.trim() && entries.length === 0)} className="btn-primary text-sm">
          {busy ? '发送中…' : '发送'}
        </button>
      </div>
    </div>
  )
}

function DiscussionImage({ taskId, image }) {
  const [src, setSrc] = useState('')
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    api('/ops/tasks/' + taskId + '/discussion-image/' + image.id)
      .then(p => setSrc('data:' + p.mime + ';base64,' + p.base64))
      .catch(() => setFailed(true))
  }, [taskId, image.id])
  if (failed) return <span className="text-muted text-xs">图片加载失败</span>
  return src
    ? <img src={src} alt="交流截图" className="discussion-image max-h-[200px] rounded-lg border border-line cursor-zoom-in" onClick={() => window.open(src, '_blank')} />
    : <div className="h-16 w-24 rounded-lg border border-line bg-white grid place-items-center text-muted text-xs">加载中…</div>
}
