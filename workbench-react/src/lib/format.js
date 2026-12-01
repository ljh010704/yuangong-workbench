// ── 展示层常量与格式化：1:1 移植自原版（names/13态/案件9态/cash/duration/dt）──
export const names = {
  queued: '待处理', active: '进行中', paused: '已暂缓', interrupted: '紧急插队后待恢复',
  waiting: '等待老板', awaiting_ack: '回复待确认', submitted: '待老板验收', completed: '已验收完成',
  handoff: '已交接待代班', covered: '代班已验收', withdrawn: '代班已撤销', retired: '旧计划已停用',
  cancelled: '已取消'
}
export const actions = {
  dispatch: '老板派单', start: '开始处理', pause: '暂缓', resume: '恢复', interrupt: '紧急插队',
  complete: '完成并提交验收', problem: '遇到问题', reply: '老板回复', reply_received: '收到回复，恢复排队',
  approve: '老板验收通过', ack: '确认收到', reminder: '一次催办', settings: '调整工作设置',
  case_created: '售后建案', case_boss_replied: '案件回复', case_deadline_escalated: '临期升级老板',
  case_coverage_handoff: '案件代班交接', case_recheck_due: '复查到期恢复', dispatch_reassigned: '改派执行人',
  dispatch_updated: '派单调整', dispatch_handoff: '接手临时任务', urgent_queued: '紧急任务排队',
  cancel: '任务取消', schedule_boundary: '工作时段重排', product_exception: '商品异常申报',
  product_exception_decided: '商品异常已处理', engine: '任务同步', grant: '休息额度调整', book: '休息预约', cover: '代班安排'
}
export const caseStateNames = {
  new: '待核实', processing: '处理中', wait_upstream: '等上游', wait_courier: '等快递',
  wait_warehouse: '等中转仓', wait_customer: '等客户', employee_review: '结案待验收',
  escalated: '已升级老板', closed: '已结案'
}
export function duration(seconds) {
  const s = Math.max(0, Math.floor(seconds || 0))
  return s >= 3600 ? Math.floor(s / 3600) + '小时' + Math.floor((s % 3600) / 60) + '分' : Math.floor(s / 60) + '分' + (s % 60) + '秒'
}
export function cash(c) {
  return c === null || c === undefined ? '未核实' : '¥ ' + (c / 100).toFixed(2)
}
export function dt(epoch, style) {
  if (epoch == null) return '—'
  const d = new Date(epoch * 1000)
  const now = new Date()
  if (style === 'full') return d.toLocaleString('zh-CN', { hour12: false })
  const hm = d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })
  const same = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate()
  if (same(d, now)) return '今天 ' + hm
  const y = new Date(now); y.setDate(y.getDate() - 1)
  if (same(d, y)) return '昨天 ' + hm
  return d.getFullYear() === now.getFullYear()
    ? `${d.getMonth() + 1}-${d.getDate()} ${hm}`
    : `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()} ${hm}`
}
export function plain(raw) {
  const doc = new DOMParser().parseFromString(raw || '', 'text/html')
  doc.querySelectorAll('p,li,h1,h2,h3,br').forEach(e => e.append('\n'))
  return doc.body.textContent
}
