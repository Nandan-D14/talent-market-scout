const USER_ID_STORAGE_KEY = 'tms_user_id'

export function makeId(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : Date.now() + '-' + Math.random().toString(36).slice(2)
}

export function getUserId(): string {
  try {
    const existing = window.localStorage.getItem(USER_ID_STORAGE_KEY)
    if (existing && /^[A-Za-z0-9._-]{1,64}$/.test(existing)) return existing
    const generated = makeId()
    window.localStorage.setItem(USER_ID_STORAGE_KEY, generated)
    return generated
  } catch {
    return 'default'
  }
}
