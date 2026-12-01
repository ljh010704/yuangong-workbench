import { useRef, useState } from 'react'
import { api } from '../lib/api.js'
import { IMAGE_ACCEPT, IMAGE_MAX_COUNT, IMAGE_MAX_TOTAL, checkImages, filesFromTransfer } from '../lib/images.js'

// 任务截图选择器：可粘贴、拖入或选择多张截图（移植原版 taskEvidencePicker）
// entries: [{file, previewUrl}] 本机未上传 | [{id}] 已持久化；由父级持有并通过 onChange 回传
export default function ImageEvidencePicker({ entries, onChange, taskId, label = '添加任务截图', hint }) {
  const fileRef = useRef(null)
  const [error, setError] = useState('')
  const add = files => {
    try {
      const list = Array.from(files || [])
      if (!list.length) return
      checkImages(entries, list)
      setError('')
      onChange(entries.concat(list.map(file => ({ file, previewUrl: URL.createObjectURL(file) }))))
    } catch (e) { setError(e.message) }
  }
  const remove = index => {
    const entry = entries[index]
    if (entry.previewUrl) URL.revokeObjectURL(entry.previewUrl)
    onChange(entries.filter((_, i) => i !== index))
  }
  return (
    <div className="mt-4">
      <label className="block text-[13px] font-semibold text-ink-2">{label}</label>
      <div tabIndex={0} aria-label={label + '：可在此区域直接粘贴截图'}
        onPaste={e => { const files = filesFromTransfer(e); if (files.length) { e.preventDefault(); add(files) } }}
        onDragOver={e => e.preventDefault()}
        onDrop={e => { e.preventDefault(); add(e.dataTransfer.files) }}
        className="discussion-drop mt-2 rounded-xl border border-dashed border-line-strong bg-surface-2 px-3 py-3 cursor-pointer"
        onClick={() => fileRef.current?.click()}>
        <input ref={fileRef} type="file" multiple accept={IMAGE_ACCEPT} className="hidden"
          onChange={() => { add(fileRef.current.files); fileRef.current.value = '' }} />
        <p className="text-[13px] text-ink-2 m-0">点击选择、粘贴或拖入截图</p>
        <p className="source-note m-0">{hint || '最多' + IMAGE_MAX_COUNT + '张，总计不超过 ' + Math.round(IMAGE_MAX_TOTAL / 1048576) + 'MB；PNG、JPEG 或 WebP。'}</p>
        {entries.length > 0 && (
          <div className="flex flex-wrap gap-2 mt-2">
            {entries.map((entry, i) => <Thumb key={entry.id || (entry.file.name + i)} entry={entry} index={i} taskId={taskId} onRemove={() => remove(i)} />)}
          </div>
        )}
      </div>
      {error && <p className="text-danger text-[13px] mt-1" role="alert">{error}</p>}
    </div>
  )
}

function Thumb({ entry, index, taskId, onRemove }) {
  const [src, setSrc] = useState(entry.previewUrl || '')
  const [failed, setFailed] = useState(false)
  if (!src && !failed) {
    api('/ops/tasks/' + taskId + '/discussion-image/' + entry.id)
      .then(p => setSrc('data:' + p.mime + ';base64,' + p.base64))
      .catch(() => setFailed(true))
  }
  return (
    <div className="relative group">
      {src ? <img src={src} alt={'截图 ' + (index + 1)} className="discussion-image h-20 rounded-lg border border-line" />
        : <div className="h-20 w-28 rounded-lg border border-line bg-surface-2 grid place-items-center text-muted text-xs">{failed ? '加载失败' : '加载中…'}</div>}
      <button type="button" onClick={onRemove} aria-label={'删除截图 ' + (index + 1)}
        className="absolute top-1 right-1 w-6 h-6 rounded-full bg-[#2e2925cc] text-white text-xs border-0 leading-none">×</button>
    </div>
  )
}

// 只读展示已持久化的任务截图（员工提交的证据、老板回复附件等）
export function EvidenceGallery({ taskId, ids, size = 'h-20' }) {
  if (!taskId || !ids?.length) return null
  return (
    <div className="flex flex-wrap gap-2 mt-2">
      {ids.map(id => <GalleryThumb key={id} taskId={taskId} id={id} size={size} />)}
    </div>
  )
}

function GalleryThumb({ taskId, id, size }) {
  const [src, setSrc] = useState('')
  const [failed, setFailed] = useState(false)
  if (!src && !failed) {
    api('/ops/tasks/' + taskId + '/discussion-image/' + id)
      .then(p => setSrc('data:' + p.mime + ';base64,' + p.base64))
      .catch(() => setFailed(true))
  }
  if (failed) return <span className="text-muted text-xs">截图加载失败</span>
  return src
    ? <img src={src} alt="任务截图" className={'discussion-image ' + size + ' rounded-lg border border-line cursor-zoom-in'} onClick={() => window.open(src, '_blank')} />
    : <div className={size + ' w-28 rounded-lg border border-line bg-surface-2 grid place-items-center text-muted text-xs'}>加载中…</div>
}
