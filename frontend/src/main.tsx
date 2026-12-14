import { QueryClient, QueryClientProvider, useMutation } from '@tanstack/react-query'
import '@fontsource-variable/manrope'
import {
  ArrowUp, ChevronDown, Database, Globe2, Plus, Radar, RotateCcw,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { Brief, type CompletedBriefRun, type SearchAttempt } from './market-brief'
import { AIConversation, AILoader, AIMessage, AISuggestions } from './smooth-ui'
import { PlanEditor, type SearchPlan } from './search-plan'
import './styles.css'

const queryClient = new QueryClient()
type Question = { prompt: string }
type Run =
  | {
    thread_id: string
    search_attempts: SearchAttempt[]
    notices: string[]
    status: 'needs_approval'
    questions: []
    search_plan: SearchPlan
    brief: null
    brief_markdown: null
  }
  | {
    thread_id: string
    search_attempts: SearchAttempt[]
    notices: string[]
    status: 'needs_clarification'
    questions: Question[]
    brief: null
    brief_markdown: null
  }
  | CompletedBriefRun
type RunRequest = { path: string; payload: Record<string, unknown> }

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

type Turn = { from: 'user' | 'assistant'; text: string }

function App() {
  const [connection, setConnection] = useState('Checking API…')
  const [run, setRun] = useState<Run | null>(null)
  const [history, setHistory] = useState<Turn[]>([])
  const [source, setSource] = useState('adzuna')
  const [draft, setDraft] = useState('')
  const input = useRef<HTMLTextAreaElement>(null)
  const question = run?.questions[0]
  const mutation = useMutation({
    mutationFn: submitRun,
    retry: false,
    onSuccess(response) {
      setRun(response)
      setDraft('')
      const prompts = response.questions.map(question => question.prompt)
      if (prompts.length) {
        setHistory(previous => [...previous, { from: 'assistant', text: prompts.join(' ') }])
      }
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
    const payload = question ? { message: text } : { message: text, source }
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
    setSource('adzuna')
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
              {run?.notices.map(notice => <p key={notice} className="run-notice">{notice}</p>)}
              {run?.status === 'needs_approval' && (
                <AIMessage from="assistant">
                  <PlanEditor
                    plan={run.search_plan}
                    busy={busy}
                    error={mutation.error?.message}
                    onApprove={payload => mutation.mutate({
                      path: '/api/runs/' + encodeURIComponent(run.thread_id) + '/approve',
                      payload,
                    })}
                  />
                </AIMessage>
              )}
              {busy && run?.status !== 'needs_approval' && (
                <AIMessage from="assistant">
                  <AILoader label={source === 'sample' ? 'Analyzing sample postings' : 'Reading your request'} />
                </AIMessage>
              )}
              {run?.status === 'completed' && <AIMessage from="assistant"><Brief run={run} /></AIMessage>}
            </div>
          </AIConversation>
        ) : (
          <div className="intro">
            <div className="orb" aria-hidden="true" />
            <h1>Which market should we scout?</h1>
            <p>Describe who you’re hiring and where. Review the search plan before I check live postings.</p>
          </div>
        )}
        {run?.status === 'needs_approval' ? null : run?.brief ? (
          <button className="restart" onClick={reset}><RotateCcw size={16} />Start a new search</button>
        ) : (
          <div className="compose-area">
            {mutation.isError && <p role="alert">{mutation.error.message}</p>}
            <form className="composer" onSubmit={event => { event.preventDefault(); send() }}>
              <textarea
                ref={input}
                aria-label={question?.prompt ?? 'Hiring request'}
                placeholder={question ? 'Type your answer…' : 'Try “Data Analyst in Bangalore”'}
                rows={2}
                maxLength={2000}
                value={draft}
                disabled={busy}
                onChange={event => setDraft(event.target.value)}
                onKeyDown={event => {
                  if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                    event.preventDefault()
                    send()
                  }
                }}
              />
              <div className="toolbar">
                <label className="source">
                  {source === 'adzuna' ? <Globe2 size={16} /> : <Database size={16} />}
                  {source === 'adzuna' ? 'Live Adzuna search' : 'Sample postings'}
                  {!run && <ChevronDown size={14} />}
                  <select aria-label="Data source" disabled={busy || !!run} value={source}
                    onChange={event => setSource(event.target.value)}>
                    <option value="adzuna">Live Adzuna search</option>
                    <option value="sample">Sample postings</option>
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
