import { api, post } from './api.js'

// 图片证据管线（对齐后端校验）：仅 PNG/JPEG/WebP，单张≤1MB，单次总计≤2MB，最多4张
export const IMAGE_ACCEPT = 'image/png,image/jpeg,image/webp'
export const IMAGE_MAX_ONE = 1048576
export const IMAGE_MAX_TOTAL = 2 * 1048576
export const IMAGE_MAX_COUNT = 4

export function checkImages(currentEntries, files) {
  for (const f of files) {
    if (!['image/png', 'image/jpeg', 'image/webp'].includes(f.type) || f.size > IMAGE_MAX_ONE)
      throw new Error('仅支持不超过1MB的PNG、JPEG或WebP截图')
  }
  const pendingBytes = currentEntries.filter(x => x.file).reduce((n, x) => n + x.file.size, 0)
  const newBytes = files.reduce((n, x) => n + x.size, 0)
  if (currentEntries.length + files.length > IMAGE_MAX_COUNT || pendingBytes + newBytes > IMAGE_MAX_TOTAL)
    throw new Error('最多4张截图，总计不超过2MB')
}

// 从剪贴板/拖拽事件提取图片文件
export function filesFromTransfer(e) {
  const items = e.clipboardData?.items || e.dataTransfer?.items || []
  return Array.from(items).filter(i => i.kind === 'file').map(i => i.getAsFile()).filter(Boolean)
}

// 把本机选择的截图上传为任务的图文消息，回读持久化 image id（1:1 对齐原版 taskEvidencePicker.persist）
export async function persistEvidence(entries, taskId, userId) {
  const files = entries.filter(x => x.file)
  if (files.length) {
    const images = await Promise.all(files.map(({ file }) => new Promise((resolve, reject) => {
      const r = new FileReader()
      r.onload = () => resolve({ mime: file.type, base64: String(r.result).split(',')[1] })
      r.onerror = () => reject(new Error('读取截图失败'))
      r.readAsDataURL(file)
    })))
    const uploaded = await post('/tasks/' + taskId + '/discussion', { text: '任务结果截图（草稿）', images }, userId)
    const messages = (await api('/ops/tasks/' + taskId + '/discussion')).messages
    const ids = messages.find(x => x.id === uploaded.id)?.images.map(x => x.id)
    if (!ids || ids.length !== files.length) throw new Error('截图已上传，正在同步，请稍后重试')
    return entries.filter(x => !files.includes(x)).concat(ids.map(id => ({ id })))
  }
  return entries
}

export const evidenceIds = entries => entries.map(x => x.id).filter(Boolean)
