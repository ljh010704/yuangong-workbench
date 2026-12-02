// ── API 层：1:1 移植自原版 workbench.js（token/401 刷新/幂等键/错误文案体系）──
export const REMEMBER_KEY = 'ops_remember_v1'
export const REMEMBER_DURATION = 3 * 24 * 60 * 60 * 1000

let token = null
const etagStore = new Map()
export function clearApiCache() { etagStore.clear() }
export function remembered() {
  try {
    const saved = JSON.parse(localStorage.getItem(REMEMBER_KEY) || 'null')
    if (saved && typeof saved.token === 'string' && saved.until > Date.now()) return saved
    if (saved) localStorage.removeItem(REMEMBER_KEY)
  } catch (e) {}
  return null
}
export function saveToken(value, rememberUntil = 0) {
  token = value
  try {
    if (value) sessionStorage.setItem('ops_token', value)
    else sessionStorage.removeItem('ops_token')
  } catch (e) {}
  try {
    if (value && rememberUntil > Date.now())
      localStorage.setItem(REMEMBER_KEY, JSON.stringify({ token: value, until: rememberUntil }))
    else localStorage.removeItem(REMEMBER_KEY)
  } catch (e) {}
}
export function initToken() {
  token = remembered()?.token || sessionStorage.getItem('ops_token')
  return token
}
export function hasToken() { return !!token }

// 离线重试队列（幂等键防重复提交）
const PENDING_PREFIX = 'ops_pending_'
export function pendingList(userId) {
  try { return JSON.parse(localStorage.getItem(PENDING_PREFIX + userId) || '[]') } catch (e) { return [] }
}
export function savePendingList(userId, list) {
  try { localStorage.setItem(PENDING_PREFIX + userId, JSON.stringify(list)) } catch (e) {}
}

export class ApiError extends Error {
  constructor(message, status, captcha) {
    super(message)
    this.status = status
    this.captcha = captcha
  }
}

export async function api(path, method = 'GET', value, key, retry = true) {
  const headers = {}
  if (token) headers.Authorization = 'Bearer ' + token
  if (key) headers['Idempotency-Key'] = key
  const cacheKey = method === 'GET' && path === '/ops/bootstrap' ? (token || '') + ':' + path : null
  if (cacheKey && etagStore.has(cacheKey)) headers['If-None-Match'] = etagStore.get(cacheKey).etag
  let body
  if (value !== undefined) {
    if (value instanceof FormData) body = value
    else {
      headers['Content-Type'] = 'application/json'
      body = JSON.stringify(value)
    }
  }
  let r
  try {
    r = await fetch('/api/v1' + path, { method, headers, body, signal: AbortSignal.timeout(20000) })
  } catch (e) {
    throw new Error(e.name === 'TimeoutError' ? '连接超时，请检查网络后重试' : '网络连接中断，请检查网络后重试')
  }
  if (r.status === 304 && cacheKey && etagStore.has(cacheKey)) {
    return etagStore.get(cacheKey).data
  }
  let result
  try { result = await r.json() } catch (e) { throw new Error('服务返回异常，请刷新重试') }
  if (r.status === 401 && token && retry && path !== '/login' && path !== '/user/token/refresh') {
    try {
      const refreshed = await api('/user/token/refresh', 'POST', {}, undefined, false)
      if (refreshed.token) {
        saveToken(refreshed.token, remembered()?.until || 0)
        return api(path, method, value, key, false)
      }
    } catch (e) {
      if (e.status !== 401 && e.status !== 403) throw e
    }
  }
  if (!r.ok) {
    const err = new ApiError(result.message || '操作失败', r.status, result.captcha)
    throw err
  }
  if (result.errors?.length) throw new Error(result.errors.map(x => x.message).join('；'))
  if (cacheKey && r.headers.get('ETag')) etagStore.set(cacheKey, { etag: r.headers.get('ETag'), data: result })
  return result
}

// post：带 pending 队列的幂等提交（与原版语义一致）
export async function post(path, value, userId) {
  const records = pendingList(userId)
  let job = records.find(j => j.path === path && JSON.stringify(j.value) === JSON.stringify(value))
  if (!job) {
    job = { path, value, key: crypto.randomUUID(), created: Date.now() }
    records.push(job)
    savePendingList(userId, records)
  }
  try {
    const r = await api('/ops' + path, 'POST', value, job.key)
    savePendingList(userId, pendingList(userId).filter(j => j.key !== job.key))
    return r
  } catch (e) {
    if (e.status && e.status < 500 && e.status !== 401)
      savePendingList(userId, pendingList(userId).filter(j => j.key !== job.key))
    throw e
  }
}
