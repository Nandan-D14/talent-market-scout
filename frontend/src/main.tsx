import { QueryClient, QueryClientProvider, useMutation } from '@tanstack/react-query'
import '@fontsource-variable/manrope'
import {
  ArrowUp, ChartNoAxesColumnIncreasing, ChevronDown, Database, FileText,
  Globe2, ListFilter, Plus, Radar, RotateCcw,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { AIConversation, AILoader, AIMessage, AISuggestions } from './smooth-ui'
import './styles.css'

const queryClient = new QueryClient()
const regions = new Intl.DisplayNames(['en'], { type: 'region' })
const countries = 'at au be br ca ch de es fr gb in it mx nl nz pl sg us za'
  .split(' ')
  .map((code) => ({ code, label: regions.of(code.toUpperCase()) ?? code.toUpperCase() }))
  .sort((a, b) => a.label.localeCompare(b.label))
type Question = { field: 'role' | 'location'; prompt: string }
type SearchAttempt = {
  title_query: string
  lookback_days: number
  new_relevant_postings: number
  error: string | null
}
type MarketBrief = {
  role: string
  location: string
  source: 'sample' | 'adzuna'
  posting_count: number
  posting_shortfall: number
  summary: string
  skills: Record<string, number>
}
type Run = { thread_id: string; search_attempts: SearchAttempt[] } & (
  | { status: 'needs_clarification'; questions: Question[]; brief: null }
  | { status: 'completed'; questions: []; brief: MarketBrief }
)
type CompletedRun = Extract<Run, { status: 'completed' }>
type RunRequest = { path: string; payload: Record<string, string> }

async function submitRun({ path, payload }: RunRequest): Promise<Run> {
  let response
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  } catch {
    throw new Error('Could not reach the backend. Check the connection and try again.')
  }

  const data: unknown = await response.json().catch(() => null)
  if (!response.ok || !data) {
    const detail = data && typeof data === 'object' && 'detail' in data ? data.detail : null
    const message = Array.isArray(detail)
      ? detail.map((item: unknown) => (
        item && typeof item === 'object' && 'msg' in item && typeof item.msg === 'string' ? item.msg : ''
      )).filter(Boolean).join(' ')
      : detail
    throw new Error(typeof message === 'string' ? message : `Request failed (HTTP ${response.status}).`)
  }
  return data as Run
}

function Brief({ run }: { run: CompletedRun }) {
  const { brief, search_attempts: attempts } = run
  const skills = Object.entries(brief.skills)

  return (
    <section className="brief-content" aria-labelledby="brief-heading">
      <div className="panel-heading">
        <span className="panel-icon"><FileText size={20} aria-hidden="true" /></span>
        <div>
          <h2 id="brief-heading" tabIndex={-1}>Market brief</h2>
          <p>{brief.role} · {brief.location}</p>
        </div>
      </div>
      <div className="brief-metric">
        <strong>{brief.posting_count.toLocaleString()}</strong>
        <span>Postings analyzed</span>
        <span className="source-tag"><Database size={14} aria-hidden="true" />{brief.source === 'adzuna' ? 'Adzuna' : 'Sample data'}</span>
      </div>
      <p className="brief-summary">{brief.summary}</p>
      {brief.posting_shortfall > 0 && brief.source === 'adzuna' && (
        <p>The search fell {brief.posting_shortfall} postings short of the target.</p>
      )}
      <h3><ChartNoAxesColumnIncreasing size={17} aria-hidden="true" /> Requested skills</h3>
      {skills.length ? (
        <ul className="skills">
          {skills.map(([skill, count]) => (
            <li key={skill}>
              <span>{skill}</span><span>{count}</span>
              <div className="skill-track" aria-hidden="true">
                <div style={{ width: `${Math.min(100, 100 * count / Math.max(1, brief.posting_count))}%` }} />
              </div>
            </li>
          ))}
        </ul>
      ) : <p>No skill mentions were available.</p>}
      {attempts.length > 0 && (
        <details className="attempts">
          <summary><ListFilter size={16} aria-hidden="true" />Search attempts<ChevronDown size={16} aria-hidden="true" /></summary>
          <ol>
            {attempts.map((attempt, index) => (
              <li key={index}>
                {attempt.title_query} · {attempt.lookback_days} days · {attempt.new_relevant_postings} new postings
                {attempt.error && <p>{attempt.error}</p>}
              </li>
            ))}
          </ol>
        </details>
      )}
    </section>
  )
}


type Turn = { from: 'user' | 'assistant'; text: string }

function parseRequest(text: string): RunRequest['payload'] | null {
  const match = text.match(/^(.+?)(?:\s+in\s+|,\s*)(.+)$/i)
  if (!match) return null
  const role = match[1].trim().replace(/^(?:find|search for|research|show me)\s+/i, '').replace(/\s+(?:jobs|postings|roles)$/i, '')
  const location = match[2].trim().replace(/[?.]$/, '')
  return role && location ? { role, location } : null
}

function App() {
  const [connection, setConnection] = useState('Checking API…')
  const [run, setRun] = useState<Run | null>(null)
  const [history, setHistory] = useState<Turn[]>([])
  const [country, setCountry] = useState('')
  const [draft, setDraft] = useState('')
  const [hint, setHint] = useState('')
  const input = useRef<HTMLTextAreaElement>(null)
  const question = run?.questions[0]
  const mutation = useMutation({
    mutationFn: submitRun,
    retry: false,
    onSuccess(response) {
      setRun(response)
      setDraft('')
      const next = response.questions[0]
      if (next) setHistory(previous => [...previous, { from: 'assistant', text: next.prompt }])
    },
  })
  const busy = mutation.isPending
  const started = history.length > 0

  useEffect(() => {
    const controller = new AbortController()

    async function checkConnection() {
      try {
        const response = await fetch('/api/health', { signal: controller.signal })
        if (!response.ok) throw new Error('Health request failed')

        const { status } = await response.json()
        setConnection(status === 'ok' ? 'API connected' : 'API unavailable')
      } catch {
        if (!controller.signal.aborted) setConnection('API unavailable')
      }
    }

    checkConnection()
    return () => controller.abort()
  }, [])

  useEffect(() => {
    if (!busy && started && !run?.brief) input.current?.focus()
  }, [busy, started, run])

  function send() {
    const text = draft.trim()
    if (!text || busy) return
    const payload = question ? { [question.field]: text } : parseRequest(text)
    if (!payload) {
      setHint('Include a role and location, like “Data Analyst in Bangalore”.')
      return
    }
    if (!question && country) payload.country = country
    setHint('')
    setHistory(previous => {
      const turns = mutation.isError ? previous.slice(0, -1) : previous
      return [...turns, { from: 'user', text }]
    })
    mutation.mutate({
      path: run ? '/api/runs/' + encodeURIComponent(run.thread_id) + '/resume' : '/api/runs',
      payload,
    })
  }

  function reset() {
    mutation.reset()
    setRun(null)
    setHistory([])
    setCountry('')
    setHint('')
    setDraft('')
  }

  return (
    <>
      <header className="topbar">
        <div className="brand"><Radar size={26} />Talent Market Scout</div>
        <div className="actions">
          <span role="status" className="connection" data-connected={connection === 'API connected'}>
            <span />{connection}
          </span>
          {started && <button disabled={busy} onClick={reset}><Plus size={16} /> New chat</button>}
        </div>
      </header>
      <main className={started ? 'active' : 'welcome'}>
        {started ? (
          <AIConversation contentKey={history.length + ':' + mutation.status}>
            <div className="messages" role="log" aria-label="Market research conversation">
              {history.map((turn, index) => (
                <AIMessage key={index} from={turn.from}>{turn.text}</AIMessage>
              ))}
              {busy && <AIMessage from="assistant"><AILoader label="Working on your request" /></AIMessage>}
              {run?.status === 'completed' && <AIMessage from="assistant"><Brief run={run} /></AIMessage>}
            </div>
          </AIConversation>
        ) : (
          <div className="intro">
            <div className="orb" aria-hidden="true" />
            <h1>Which market should we scout?</h1>
            <p>Tell me the role and location. I’ll check job postings and highlight the most requested skills.</p>
          </div>
        )}
        {run?.brief ? (
          <button className="restart" onClick={reset}><RotateCcw size={16} />Start a new search</button>
        ) : (
          <div className="compose-area">
            {(hint || mutation.isError) && <p role="alert">{hint || mutation.error?.message}</p>}
            <form className="composer" onSubmit={event => { event.preventDefault(); send() }}>
              <textarea
                ref={input}
                aria-label={question?.prompt ?? 'Hiring request'}
                placeholder={question ? 'Type your answer…' : 'Try “Data Analyst in Bangalore”'}
                rows={2}
                maxLength={question ? 200 : 405}
                value={draft}
                disabled={busy}
                onChange={event => { setDraft(event.target.value); setHint('') }}
                onKeyDown={event => {
                  if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                    event.preventDefault()
                    send()
                  }
                }}
              />
              <div className="toolbar">
                <label className="source">
                  {country ? <Globe2 size={16} /> : <Database size={16} />}
                  {country ? 'Adzuna · ' + regions.of(country.toUpperCase()) : 'Sample postings'}
                  {!run && <ChevronDown size={14} />}
                  <select aria-label="Data source" disabled={busy || !!run} value={country}
                    onChange={event => setCountry(event.target.value)}>
                    <option value="">Sample postings</option>
                    <optgroup label="Live Adzuna search">
                      {countries.map(({ code, label }) => <option key={code} value={code}>{label}</option>)}
                    </optgroup>
                  </select>
                </label>
                <button type="submit" className="send" aria-label="Send message" disabled={busy || !draft.trim()}>
                  <ArrowUp size={21} />
                </button>
              </div>
            </form>
            {!started && (
              <AISuggestions onSelect={value => {
                setDraft(value)
                setCountry('')
                setHint('')
                input.current?.focus()
              }} />
            )}
          </div>
        )}
      </main>
    </>
  )
}

const root = document.getElementById('root')
if (!root) throw new Error('Missing React root element')

createRoot(root).render(
  <QueryClientProvider client={queryClient}>
    <App />
  </QueryClientProvider>,
)
