import { useEffect, useRef, useState } from 'react'
import { buildLlmHeaders, loadLlmConfig } from '../lib/storage/llm'
import { getUserId } from '../lib/storage/identity'
import { submitRun } from './api'
import { StreamUnavailableError, streamApproval, type StreamJobSample, type StreamProgressEvent } from './stream'
import type { ApprovalPayload, Run } from './types'

export function useApprovalStream() {
  const [streaming, setStreaming] = useState(false)
  const [error, setError] = useState<string>()
  const [events, setStreamEvents] = useState<StreamProgressEvent[]>([])
  const [samples, setStreamSamples] = useState<StreamJobSample[]>([])
  const activeRequest = useRef<AbortController | null>(null)

  useEffect(() => () => activeRequest.current?.abort(), [])

  function reset() {
    activeRequest.current?.abort()
    activeRequest.current = null
    setStreaming(false)
    setError(undefined)
    setStreamEvents([])
    setStreamSamples([])
  }

  async function approve(threadId: string, payload: ApprovalPayload): Promise<Run | undefined> {
    reset()
    const controller = new AbortController()
    const { signal } = controller
    activeRequest.current = controller
    setStreaming(true)
    const path = '/api/runs/' + encodeURIComponent(threadId) + '/approve'

    try {
      let run: Run
      try {
        run = await streamApproval<Run>({
          path: path + '/stream',
          payload,
          userId: getUserId(),
          extraHeaders: buildLlmHeaders(loadLlmConfig()),
          signal,
          onProgress(event) {
            if (signal.aborted) return
            setStreamEvents(previous => [...previous, event])
            const incoming = event.sample_jobs
            if (incoming?.length) {
              setStreamSamples(previous => {
                const seen = new Set(
                  previous.map(item => `${item.title.toLowerCase()}::${(item.employer ?? '').toLowerCase()}`),
                )
                const fresh = incoming.filter(item => {
                  const key = `${item.title.toLowerCase()}::${(item.employer ?? '').toLowerCase()}`
                  if (seen.has(key)) return false
                  seen.add(key)
                  return true
                })
                return fresh.length ? [...fresh, ...previous].slice(0, 6) : previous
              })
            }
          },
        })
      } catch (error) {
        if (!(error instanceof StreamUnavailableError) || signal.aborted) throw error
        run = await submitRun({ path, payload, signal })
      }
      if (!signal.aborted) return run
    } catch (error) {
      if (!signal.aborted && !(error instanceof DOMException && error.name === 'AbortError')) {
        setError(error instanceof Error ? error.message : 'Search failed.')
      }
    } finally {
      if (activeRequest.current === controller) {
        activeRequest.current = null
        setStreaming(false)
      }
    }
  }

  return { streaming, events, samples, error, approve, reset, clearError: () => setError(undefined) }
}
