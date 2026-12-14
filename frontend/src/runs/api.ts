import { buildLlmHeaders, loadLlmConfig } from '../lib/storage/llm'
import { getUserId } from '../lib/storage/identity'
import { parseErrorDetail } from './stream'
import type { Run, ThreadSummary, UserPreferences } from './types'

export type RunRequest = { path: string; payload: Record<string, unknown>; signal?: AbortSignal }

export async function submitRun({ path, payload, signal }: RunRequest): Promise<Run> {
  let response
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...userHeaders(),
        ...buildLlmHeaders(loadLlmConfig()),
      },
      body: JSON.stringify(payload),
      signal,
    })
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err
    }
    throw new Error('Could not reach the backend. Check the connection and try again.')
  }

  const data: unknown = await response.json().catch(() => null)
  if (!response.ok || !data) {
    throw new Error(parseErrorDetail(data, response.status))
  }
  return data as Run
}


export async function fetchRun(threadId: string, signal?: AbortSignal): Promise<Run | null> {
  const response = await fetch('/api/runs/' + encodeURIComponent(threadId), { signal, headers: userHeaders() })
  if (response.status === 404) return null
  if (!response.ok) throw new Error('Could not load the saved run.')
  return response.json()
}

export async function fetchPreferences(signal?: AbortSignal): Promise<UserPreferences | null> {
  const response = await fetch('/api/preferences', { signal, headers: userHeaders() })
  return response.ok ? response.json() : null
}

export async function fetchRecentThreads(signal?: AbortSignal): Promise<ThreadSummary[] | null> {
  const response = await fetch('/api/runs', { signal, headers: userHeaders() })
  return response.ok ? response.json() : null
}

export async function deletePreferences() {
  await fetch('/api/preferences', { method: 'DELETE', headers: userHeaders() })
}

function userHeaders() {
  return { 'X-User-Id': getUserId() }
}
