export type StreamJobSample = {
  title: string
  employer: string | null
}

export type StreamProgressEvent = {
  stage: string
  message: string
  title?: string
  call_id?: number
  location?: string
  query_source?: 'model' | 'planned'
  fetched?: number
  error?: string | null
  days?: number
  page?: number
  max_pages?: number
  api_total_count?: number | null
  matched_so_far?: number
  target?: number
  postings_so_far?: number
  postings?: number
  batch_index?: number
  total_batches?: number
  batch_size?: number
  status?: 'started' | 'done' | 'failed'
  sample_jobs?: StreamJobSample[]
}

export class StreamUnavailableError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'StreamUnavailableError'
    this.status = status
  }
}

export function parseErrorDetail(data: unknown, fallbackStatus: number): string {
  const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : null
  const message = Array.isArray(detail)
    ? detail
      .map((item: unknown) => (
        item && typeof item === 'object' && 'msg' in item && typeof item.msg === 'string'
          ? item.msg
          : ''
      ))
      .filter(Boolean)
      .join(' ')
    : detail
  return typeof message === 'string' && message ? message : `Request failed (HTTP ${fallbackStatus}).`
}

function parseSseFrame(rawFrame: string): { event: string; data: string } | null {
  const lines = rawFrame.split(/\r?\n/)
  let event = 'message'
  const dataLines: string[] = []
  for (const line of lines) {
    if (!line || line.startsWith(':')) continue
    if (line.startsWith('event:')) {
      event = line.slice(6).trim()
    } else if (line.startsWith('data:')) {
      dataLines.push(line.slice(5).trimStart())
    }
  }
  if (!dataLines.length) return null
  return { event, data: dataLines.join('\n') }
}

export async function streamApproval<T>({
  path,
  payload,
  userId,
  extraHeaders,
  signal,
  onProgress,
}: {
  path: string
  payload: Record<string, unknown>
  userId: string
  extraHeaders?: Record<string, string>
  signal?: AbortSignal
  onProgress: (event: StreamProgressEvent) => void
}): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: {
        'Accept': 'text/event-stream',
        'Content-Type': 'application/json',
        'X-User-Id': userId,
        ...extraHeaders,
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

  if (!response.ok) {
    const data: unknown = await response.json().catch(() => null)
    const detail = parseErrorDetail(data, response.status)
    if (
      response.status === 405
      || (response.status === 404 && detail !== 'Run not found')
    ) {
      throw new StreamUnavailableError(response.status, detail)
    }
    throw new Error(detail)
  }

  if (!response.body) {
    throw new Error('Streaming is unavailable in this browser response.')
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder('utf-8')
  let buffer = ''
  let finalPayload: T | undefined

  const processFrame = (frameText: string) => {
    const parsed = parseSseFrame(frameText)
    if (!parsed) return
    let jsonPayload: unknown
    try {
      jsonPayload = JSON.parse(parsed.data)
    } catch {
      return
    }
    if (parsed.event === 'progress') {
      onProgress(jsonPayload as StreamProgressEvent)
    } else if (parsed.event === 'error') {
      const detail = (
        jsonPayload && typeof jsonPayload === 'object' && 'detail' in jsonPayload
        && typeof jsonPayload.detail === 'string'
      )
        ? jsonPayload.detail
        : 'Search failed.'
      throw new Error(detail)
    } else if (parsed.event === 'done') {
      finalPayload = jsonPayload as T
    }
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      if (value) {
        buffer += decoder.decode(value, { stream: !done })
        const frames = buffer.split(/\r?\n\r?\n/)
        buffer = frames.pop() ?? ''
        for (const frame of frames) {
          processFrame(frame)
          if (finalPayload !== undefined) {
            return finalPayload
          }
        }
      }
      if (done) break
    }
    const tail = buffer + decoder.decode()
    if (tail.trim()) {
      processFrame(tail)
    }
  } finally {
    reader.releaseLock()
  }

  if (finalPayload !== undefined) {
    return finalPayload
  }
  throw new Error('Search stream ended unexpectedly. Please try again.')
}
