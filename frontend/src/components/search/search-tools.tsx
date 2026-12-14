import { useState } from 'react'
import type { BriefArtifact } from '../../reports/report-data'
import { AIToolCall } from '../chat/smooth-ui'
import type { StreamProgressEvent } from '../../runs/stream'

type SearchCall = {
  id: number
  title: string
  location: string
  days: number
  source: 'model' | 'planned'
  total?: number | null
  fetched?: number
  relevant?: number
  error?: string | null
  running?: boolean
}

export function LiveSearchTools({ events, error }: { events: StreamProgressEvent[]; error?: string }) {
  const calls = new Map<number, SearchCall>()
  for (const event of events) {
    if (event.stage !== 'tool_call' || !event.call_id || !event.title || !event.days
      || !event.location || !event.query_source) continue
    calls.set(event.call_id, {
      id: event.call_id,
      title: event.title,
      location: event.location,
      days: event.days,
      source: event.query_source,
      running: event.status === 'started' && !error,
      error: event.status === 'started' ? error : event.error,
      total: event.api_total_count,
      fetched: event.fetched,
    })
  }
  return <SearchTools calls={[...calls.values()]} compact />
}

export function SavedSearchTools({ artifact, compact = false }: { artifact: BriefArtifact; compact?: boolean }) {
  if (artifact.brief.source !== 'adzuna') return null
  const calls = artifact.search_attempts.map((attempt, index) => ({
    id: index + 1,
    title: attempt.title_query,
    location: artifact.brief.location,
    days: attempt.lookback_days,
    source: attempt.query_source,
    total: attempt.api_total_count,
    relevant: attempt.new_relevant_postings,
    error: attempt.error,
  }))
  return <SearchTools calls={calls} compact={compact} />
}

function SearchTools({ calls, compact }: { calls: SearchCall[]; compact: boolean }) {
  const [expanded, setExpanded] = useState(false)
  if (!calls.length) return null
  const collapsible = compact && calls.length > 2
  return (
    <div className="search-tools">
      {collapsible && (
        <button type="button" className="tool-history" aria-expanded={expanded} onClick={() => setExpanded(!expanded)}>
          {expanded ? 'Hide' : 'Show'} {calls.length - 1} earlier tool calls
        </button>
      )}
      {calls.map((call, index) => {
        if (collapsible && !expanded && index < calls.length - 1) return null
        return (
          <AIToolCall
            key={call.id}
            name="search_adzuna"
            status={call.running ? 'running' : call.error ? 'error' : 'success'}
            summary={`${call.title} · ${call.days}d${call.error ? ' · Failed' : ''}`}
            args={
              <>
                <code>{JSON.stringify({ title: call.title })}</code>
                <div>{call.location} · Last {call.days} days · {call.source === 'model' ? 'Model-selected title' : 'Planned title'}</div>
              </>
            }
            result={!call.running && (
              <>
                {call.error && <div className="tool-error">{call.error}</div>}
                {call.fetched != null && <div>{call.fetched} new postings fetched before relevance checks</div>}
                {call.relevant != null && <div>{call.relevant} new relevant postings</div>}
                {call.total != null && <div>Unfiltered API total: {call.total.toLocaleString()}</div>}
              </>
            )}
          />
        )
      })}
    </div>
  )
}
