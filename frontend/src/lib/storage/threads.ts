import { readJson, removeKey, writeJson } from './local'

const ACTIVE_THREAD_KEY = 'tms_active_thread_id'
const RUN_CACHE_PREFIX = 'tms_run_cache:'

export function loadActiveThreadId(): string | null {
  try {
    const value = window.localStorage.getItem(ACTIVE_THREAD_KEY)?.trim()
    return value || null
  } catch {
    return null
  }
}

export function saveActiveThreadId(threadId: string | null): void {
  if (!threadId) {
    removeKey(ACTIVE_THREAD_KEY)
    return
  }
  try {
    window.localStorage.setItem(ACTIVE_THREAD_KEY, threadId)
  } catch {
    // Ignore storage errors.
  }
}

export function loadCachedRun<T>(threadId: string): T | null {
  return readJson<T>(RUN_CACHE_PREFIX + threadId)
}

export function saveCachedRun(threadId: string, run: unknown): void {
  writeJson(RUN_CACHE_PREFIX + threadId, run)
}

export function clearCachedRun(threadId: string): void {
  removeKey(RUN_CACHE_PREFIX + threadId)
}

export function getThreadIdFromUrl(): string | null {
  try {
    const value = new URLSearchParams(window.location.search).get('thread')?.trim()
    return value || null
  } catch {
    return null
  }
}

export function syncThreadIdToUrl(threadId: string | null) {
  try {
    const url = new URL(window.location.href)
    if (threadId) {
      url.searchParams.set('thread', threadId)
    } else {
      url.searchParams.delete('thread')
    }
    window.history.replaceState({}, '', url.pathname + url.search + url.hash)
  } catch {
    // Ignore history errors in restricted environments.
  }
}
