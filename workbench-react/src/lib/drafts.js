// ── IndexedDB 双草稿：1:1 移植自原版 localDailyDraft（ops-v4-drafts 库）──
export function localDailyDraft(key, value) {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('ops-v4-drafts', 1)
    request.onupgradeneeded = () => request.result.createObjectStore('drafts')
    request.onerror = () => reject(request.error)
    request.onsuccess = () => {
      const db = request.result
      const tx = db.transaction('drafts', value === undefined ? 'readonly' : 'readwrite')
      const store = tx.objectStore('drafts')
      const op =
        value === undefined ? store.get(key) : value === null ? store.delete(key) : store.put(value, key)
      let result
      op.onsuccess = () => { result = op.result }
      tx.oncomplete = () => { db.close(); resolve(result) }
      tx.onerror = () => { db.close(); reject(tx.error) }
    }
  })
}
