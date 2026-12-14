import { useEffect, useRef, useState } from 'react'
import { loadArtifactUi } from '../lib/storage/artifact-ui'
import {
  clearCachedRun,
  getThreadIdFromUrl,
  loadActiveThreadId,
  loadCachedRun,
  saveActiveThreadId,
  saveCachedRun,
  syncThreadIdToUrl,
} from '../lib/storage/threads'
import { fetchRecentThreads, fetchRun } from './api'
import type { Run, ThreadSummary } from './types'

export function readInitialSession() {
  const threadId = getThreadIdFromUrl() ?? loadActiveThreadId()
  return {
    threadId,
    cachedRun: threadId ? loadCachedRun<Run>(threadId) : null,
    artifactUi: threadId ? loadArtifactUi(threadId) : null,
  }
}

export function rememberRun(run: Run) {
  syncThreadIdToUrl(run.thread_id)
  saveActiveThreadId(run.thread_id)
  saveCachedRun(run.thread_id, run)
}

export function useSavedThreads({
  restoringOnMount,
  initializePreferences,
  onRestore,
  onMissingRun,
}: {
  restoringOnMount: boolean
  initializePreferences: (signal: AbortSignal) => Promise<void>
  onRestore: (run: Run, forceOpenArtifact: boolean) => void
  onMissingRun: () => void
}) {
  const [recentThreads, setRecentThreads] = useState<ThreadSummary[]>([])
  const [restoring, setRestoring] = useState(restoringOnMount)
  const [restoreNotice, setRestoreNotice] = useState<string | null>(null)
  const restoreRequest = useRef<AbortController | null>(null)

  async function refreshRecentThreads(signal?: AbortSignal) {
    try {
      const threads = await fetchRecentThreads(signal)
      if (threads && !signal?.aborted) setRecentThreads(threads)
    } catch {
      // Thread history is optional.
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    const { signal } = controller

    async function initialize() {
      await initializePreferences(signal)
      await refreshRecentThreads(signal)
      if (signal.aborted) return

      const threadId = getThreadIdFromUrl() ?? loadActiveThreadId()
      if (!threadId) {
        setRestoring(false)
        return
      }
      syncThreadIdToUrl(threadId)
      try {
        const restored = await fetchRun(threadId, signal)
        if (signal.aborted) return
        if (restored) {
          onRestore(restored, false)
          setRestoreNotice(null)
        } else if (loadCachedRun<Run>(threadId)?.artifacts?.length) {
          setRestoreNotice('Showing your locally saved brief. The backend checkpoint was cleared on restart.')
        } else {
          syncThreadIdToUrl(null)
          saveActiveThreadId(null)
          clearCachedRun(threadId)
          onMissingRun()
          setRestoreNotice('Previous run was not found. Configure DATABASE_URL for persistence across backend restarts.')
        }
      } catch {
        if (!signal.aborted && !loadCachedRun<Run>(threadId)) {
          setRestoreNotice('Could not restore the previous run right now.')
        }
      } finally {
        if (!signal.aborted) setRestoring(false)
      }
    }

    restoreRequest.current = controller
    void initialize()
    return () => {
      controller.abort()
      restoreRequest.current?.abort()
    }
  }, [])

  async function open(threadId: string) {
    restoreRequest.current?.abort()
    const controller = new AbortController()
    restoreRequest.current = controller
    const { signal } = controller
    setRestoring(true)
    setRestoreNotice(null)
    try {
      const restored = await fetchRun(threadId, signal)
      if (signal.aborted) return
      if (restored) {
        onRestore(restored, true)
      } else {
        setRestoreNotice('Could not load that saved run.')
      }
    } catch {
      if (!signal.aborted) setRestoreNotice('Could not load that saved run right now.')
    } finally {
      if (restoreRequest.current === controller) {
        restoreRequest.current = null
        setRestoring(false)
      }
    }
  }

  function reset() {
    restoreRequest.current?.abort()
    restoreRequest.current = null
    setRestoring(false)
    setRestoreNotice(null)
    syncThreadIdToUrl(null)
    saveActiveThreadId(null)
  }

  return {
    recentThreads, restoring, restoreNotice, open, reset, refreshRecentThreads,
    clearNotice: () => setRestoreNotice(null),
  }
}
