import { Check, KeyRound, ListFilter, Plus, RotateCcw, X } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import { AILoader } from './smooth-ui'
import { LiveSearchTools } from './search-tools'
import { loadPlanDraft, savePlanDraft } from './storage'
import type { StreamJobSample, StreamProgressEvent } from './stream'

const regions = new Intl.DisplayNames(['en'], { type: 'region' })
export const COUNTRIES = 'at au be br ca ch de es fr gb in it mx nl nz pl sg us za'
  .split(' ')
  .map((code) => ({ code, label: regions.of(code.toUpperCase()) ?? code.toUpperCase() }))
  .sort((a, b) => a.label.localeCompare(b.label))

export const CURRENCIES = ['USD', 'GBP', 'EUR', 'INR', 'CAD', 'AUD', 'SGD', 'CHF', 'NZD', 'BRL', 'MXN', 'PLN', 'ZAR'] as const
export type WorkArrangement = 'remote' | 'hybrid' | 'onsite'

export type SearchPlan = {
  titles: string[]
  location: string
  country: string
  seniority?: string | null
  work_arrangement?: WorkArrangement | null
  preferred_currency?: string | null
  max_days: number
  target_postings: number
  rationale?: string | null
}

type ApprovalPayload = {
  titles: string[]
  location: string
  country: string
  max_days: number
  seniority?: string | null
  work_arrangement?: WorkArrangement | null
  preferred_currency?: string | null
}

type PlanProps = {
  threadId: string
  plan: SearchPlan
  busy: boolean
  error?: string
  streamEvents?: StreamProgressEvent[]
  streamSamples?: StreamJobSample[]
  onApprove: (approval: ApprovalPayload) => void
  onOpenApiKey?: () => void
}

function StreamProgressFeed({
  events,
  samples,
  targetPostings,
}: {
  events: StreamProgressEvent[]
  samples: StreamJobSample[]
  targetPostings: number
}) {
  if (!events.length) {
    return <AILoader label="Preparing your search" />
  }

  const latest = events[events.length - 1]
  const matchedCount = [...events]
    .reverse()
    .map(event => event.matched_so_far ?? event.postings_so_far ?? event.postings)
    .find((count): count is number => typeof count === 'number')
  const batches = new Map<number, StreamProgressEvent>()
  let totalBatches = 0
  for (const event of events) {
    if (event.stage !== 'analyzing_batch' || !event.batch_index || !event.total_batches) continue
    totalBatches = event.total_batches
    batches.set(event.batch_index, event)
  }
  const batchEntries = [...batches.entries()].sort(([first], [second]) => first - second)
  const activeBatches = batchEntries.filter(([, batch]) => batch.status === 'started')
  const completedBatches = batchEntries.filter(([, batch]) => batch.status === 'done').length
  const failedBatches = batchEntries.filter(([, batch]) => batch.status === 'failed').length
  const queuedBatches = totalBatches - batches.size
  const processingBatch = latest.stage === 'analyzing_batch'

  const milestones: string[] = []
  for (let i = events.length - 1; i >= 0 && milestones.length < 4; i -= 1) {
    if (events[i].stage === 'analyzing_batch' || events[i].stage === 'tool_call') continue
    const msg = events[i].message
    if (msg && !milestones.includes(msg)) {
      milestones.push(msg)
    }
  }
  milestones.reverse()

  return (
    <div className="stream-progress" role="status" aria-live="polite">
      <div className="stream-header">
        <AILoader label={processingBatch ? 'Analyzing skills' : latest.message} />
        <div className="stream-pills">
          {matchedCount !== undefined && (
            <span className="stream-pill">{matchedCount} / {targetPostings} matched</span>
          )}
        </div>
      </div>
      {totalBatches > 0 && (
        <div className="stream-batches">
          <div className="stream-batch-summary">
            <span>{completedBatches} of {totalBatches} batches complete</span>
            {queuedBatches > 0 && <span>{queuedBatches} queued</span>}
            {failedBatches > 0 && <span>{failedBatches} failed</span>}
          </div>
          <progress aria-label="Skill batches processed" max={totalBatches} value={completedBatches + failedBatches} />
          {activeBatches.length > 0 && (
            <ul className="stream-active-batches" aria-label="Running skill batches">
              {activeBatches.map(([index, batch]) => (
                <li key={index}>
                  <strong>Batch {index} running</strong>
                  {batch.batch_size !== undefined && (
                    <span>{batch.batch_size} {batch.batch_size === 1 ? 'posting' : 'postings'}</span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {samples.length > 0 && (
        <div className="stream-ticker" aria-label="Matched job highlights">
          {samples.slice(0, 5).map((job, idx) => (
            <span key={`${job.title}-${job.employer ?? idx}`} className="stream-ticker-item">
              <strong>{job.title}</strong>
              {job.employer ? ` · ${job.employer}` : ''}
            </span>
          ))}
        </div>
      )}
      {milestones.length > 1 && (
        <ul className="stream-steps">
          {milestones.slice(0, -1).map((step, index) => (
            <li key={`${index}-${step}`}>{step}</li>
          ))}
        </ul>
      )}
    </div>
  )
}

export function PlanEditor({
  threadId,
  plan,
  busy,
  error,
  streamEvents = [],
  streamSamples = [],
  onApprove,
  onOpenApiKey,
}: PlanProps) {
  const saved = loadPlanDraft(threadId)
  const [titles, setTitles] = useState(saved?.titles ?? plan.titles)
  const [location, setLocation] = useState(saved?.location ?? plan.location)
  const [country, setCountry] = useState(saved?.country ?? plan.country)
  const [maxDays, setMaxDays] = useState(saved?.maxDays ?? plan.max_days)
  const [seniority, setSeniority] = useState(saved?.seniority ?? (plan.seniority ?? ''))
  const [workArrangement, setWorkArrangement] = useState<string>(saved?.workArrangement ?? (plan.work_arrangement ?? ''))
  const [preferredCurrency, setPreferredCurrency] = useState(saved?.preferredCurrency ?? (plan.preferred_currency ?? ''))
  const [submittedLocation, setSubmittedLocation] = useState<{ location: string; country: string }>()
  const locationInput = useRef<HTMLInputElement>(null)
  const locationErrorId = useId()
  const locationError = error?.startsWith('Location needs review. ') ? error.slice('Location needs review. '.length) : undefined
  const showLocationError = !busy && locationError && submittedLocation?.location === location && submittedLocation?.country === country
  const otherError = locationError ? undefined : error
  const normalized = titles.map(title => title.trim().toLowerCase())
  const duplicate = new Set(normalized).size !== titles.length
  const valid = location.trim() && normalized.every(Boolean) && !duplicate

  useEffect(() => {
    savePlanDraft(threadId, {
      titles,
      location,
      country,
      maxDays,
      seniority,
      workArrangement,
      preferredCurrency,
    })
  }, [threadId, titles, location, country, maxDays, seniority, workArrangement, preferredCurrency])

  useEffect(() => {
    if (showLocationError) locationInput.current?.focus()
  }, [showLocationError])

  function submitPlan() {
    if (!valid || busy) return
    setSubmittedLocation({ location, country })
    const trimmedSeniority = seniority.trim()
    onApprove({
      titles: titles.map(title => title.trim()),
      location: location.trim(),
      country,
      max_days: maxDays,
      ...(trimmedSeniority ? { seniority: trimmedSeniority } : {}),
      ...(workArrangement ? { work_arrangement: workArrangement as WorkArrangement } : {}),
      ...(preferredCurrency ? { preferred_currency: preferredCurrency } : {}),
    })
  }

  return (
    <form className="brief-content plan" aria-label="Review search plan" onSubmit={event => {
      event.preventDefault()
      submitPlan()
    }}>
      <div className="panel-heading">
        <span className="panel-icon"><ListFilter size={22} /></span>
        <div>
          <h2>Review search plan</h2>
          <p>Adzuna · Up to {plan.target_postings} unique postings</p>
        </div>
      </div>
      <fieldset disabled={busy}>
        <div className="plan-titles">
          <div className="toolbar">
            <span>Job titles</span>
            {titles.length < 5 && (
              <button type="button" onClick={() => setTitles([...titles, ''])}><Plus size={14} />Add title</button>
            )}
          </div>
          {titles.map((title, index) => (
            <div className="plan-title" key={index}>
              <input required aria-label={`Job title ${index + 1}`} value={title} maxLength={200}
                onChange={event => setTitles(titles.map((item, i) => i === index ? event.target.value : item))} />
              {titles.length > 1 && (
                <button type="button" aria-label={`Remove title ${index + 1}`}
                  onClick={() => setTitles(titles.filter((_, i) => i !== index))}><X size={17} /></button>
              )}
            </div>
          ))}
          {duplicate && <p role="alert">Each title must be different.</p>}
        </div>
        <label>City or region
          <input ref={locationInput} required value={location} maxLength={200}
            aria-invalid={showLocationError ? true : undefined}
            aria-describedby={showLocationError ? locationErrorId : undefined}
            onChange={event => setLocation(event.target.value)} />
          {showLocationError && <span className="plan-location-error" id={locationErrorId} role="alert">{locationError}</span>}
        </label>
        <label>Country
          <select value={country} onChange={event => setCountry(event.target.value)}>
            {COUNTRIES.map(({ code, label }) => <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
        <label className="plan-window">Search window
          <select value={maxDays} onChange={event => setMaxDays(Number(event.target.value))}>
            <option value={30}>Last 30 days only</option>
            <option value={60}>30 days, then 60 if needed</option>
            <option value={90}>30 days, then 60 and 90 if needed</option>
          </select>
        </label>
        <label>Seniority (optional)
          <input
            placeholder="e.g. Senior, Mid-level"
            value={seniority}
            maxLength={100}
            onChange={event => setSeniority(event.target.value)}
          />
        </label>
        <label>Work arrangement (optional)
          <select value={workArrangement} onChange={event => setWorkArrangement(event.target.value)}>
            <option value="">Any arrangement</option>
            <option value="remote">Remote</option>
            <option value="hybrid">Hybrid</option>
            <option value="onsite">On-site</option>
          </select>
        </label>
        <label className="plan-window">Preferred currency (optional)
          <select value={preferredCurrency} onChange={event => setPreferredCurrency(event.target.value)}>
            <option value="">Local market default</option>
            {CURRENCIES.map(code => <option key={code} value={code}>{code}</option>)}
          </select>
        </label>
      </fieldset>
      {(busy || otherError) && <LiveSearchTools events={streamEvents} error={otherError} />}
      {otherError && (
        <div className="error-banner" role="alert">
          <span className="error-banner-text">{otherError}</span>
          <div className="error-banner-actions">
            <button type="button" className="retry-btn" disabled={!valid || busy} onClick={submitPlan}>
              <RotateCcw size={14} aria-hidden="true" />
              Retry
            </button>
            {onOpenApiKey && /llm failed|api key/i.test(otherError) && (
              <button type="button" className="retry-btn" disabled={busy} onClick={onOpenApiKey}>
                <KeyRound size={14} aria-hidden="true" />
                API Key
              </button>
            )}
          </div>
        </div>
      )}
      {busy ? (
        <StreamProgressFeed
          events={streamEvents}
          samples={streamSamples}
          targetPostings={plan.target_postings}
        />
      ) : (
        <button type="submit" className="approve" disabled={!valid}>
          {otherError ? <RotateCcw size={17} /> : <Check size={17} />}
          {otherError ? 'Retry search' : 'Approve and search'}
        </button>
      )}
    </form>
  )
}
