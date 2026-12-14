import { QueryClient, QueryClientProvider, useMutation } from '@tanstack/react-query'
import '@fontsource-variable/manrope'
import {
  ArrowUp, ChevronDown, Database, Globe2, History, KeyRound, Lock, PanelRightOpen, Plus, Radar, RotateCcw, SlidersHorizontal,
} from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { ApiKeyModal } from './api-key-modal'
import { ArtifactCard, ArtifactPanel } from './artifact-panel'
import { ManualIntakeForm, hasManualDraftValues } from './manual-intake'
import {
  type BriefArtifact, type CompletedBriefRun, type ConversationTurn, type SearchAttempt,
} from './report-data'
import { AIConversation, AILoader, AIMessage, AISuggestions } from './smooth-ui'
import { CURRENCIES, PlanEditor, type SearchPlan, type WorkArrangement } from './search-plan'
import {
  StreamUnavailableError,
  parseErrorDetail,
  streamApproval,
  type StreamJobSample,
  type StreamProgressEvent,
} from './stream'
import {
  EMPTY_MANUAL_DRAFT,
  buildLlmHeaders,
  clearCachedRun,
  clearComposerDraft,
  clearLlmConfig,
  clearManualDraft,
  clearPlanDraft,
  loadActiveThreadId,
  loadApiKeyPromptDismissed,
  loadArtifactUi,
  loadCachedRun,
  loadComposerDraft,
  loadLlmConfig,
  loadManualDraft,
  saveActiveThreadId,
  saveApiKeyPromptDismissed,
  saveArtifactUi,
  saveCachedRun,
  saveComposerDraft,
  saveLlmConfig,
  saveManualDraft,
  type LlmConfig,
  type ManualIntakeDraft,
} from './storage'
import './styles.css'
import './report.css'

const queryClient = new QueryClient()
const USER_ID_STORAGE_KEY = 'tms_user_id'

function makeId(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : Date.now() + '-' + Math.random().toString(36).slice(2)
}

function getUserId(): string {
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

function getThreadIdFromUrl(): string | null {
  try {
    const value = new URLSearchParams(window.location.search).get('thread')?.trim()
    return value || null
  } catch {
    return null
  }
}

function syncThreadIdToUrl(threadId: string | null) {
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

type Question = { prompt: string; choices?: string[] }
type ThreadSummary = {
  thread_id: string
  title: string
  status: 'needs_clarification' | 'needs_approval' | 'completed'
  source: 'sample' | 'adzuna'
  artifact_count: number
  updated_at: string
}
type UserPreferences = {
  preferred_currency?: string | null
  work_arrangement?: WorkArrangement | null
  max_days?: number | null
}
type Run =
  | {
    thread_id: string
    source: 'sample' | 'adzuna'
    history: ConversationTurn[]
    search_attempts: SearchAttempt[]
    notices: string[]
    status: 'needs_approval'
    questions: []
    search_plan: SearchPlan
    brief: null
    brief_markdown: null
    artifacts: BriefArtifact[]
    active_artifact_id: string | null
  }
  | {
    thread_id: string
    source: 'sample' | 'adzuna'
    history: ConversationTurn[]
    search_attempts: SearchAttempt[]
    notices: string[]
    status: 'needs_clarification'
    questions: Question[]
    brief: null
    brief_markdown: null
    artifacts: BriefArtifact[]
    active_artifact_id: string | null
  }
  | CompletedBriefRun
type ServerLlmInfo = {
  configured: boolean | null
  defaultModel: string
  defaultBaseUrl: string
}
type HealthResponse = {
  status?: string
  llm_configured?: boolean
  default_model?: string
  default_base_url?: string
}
type RunRequest = { path: string; payload: Record<string, unknown>; signal?: AbortSignal }

async function submitRun({ path, payload, signal }: RunRequest): Promise<Run> {
  let response
  try {
    response = await fetch(path, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-User-Id': getUserId(),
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

type Turn = { from: 'user' | 'assistant'; text: string; artifact_id?: string | null }

function toTurns(history: ConversationTurn[] | undefined): Turn[] {
  if (!history?.length) return []
  return history.map(turn => ({
    from: turn.sender,
    text: turn.text,
    artifact_id: turn.artifact_id ?? null,
  }))
}

function App() {
  const initialThreadId = getThreadIdFromUrl() ?? loadActiveThreadId()
  const initialCachedRun = initialThreadId ? loadCachedRun<Run>(initialThreadId) : null
  const initialComposer = loadComposerDraft()
  const initialArtifactUi = initialThreadId ? loadArtifactUi(initialThreadId) : null
  const initialArtifacts = initialCachedRun?.artifacts ?? []

  const [connection, setConnection] = useState('Checking API…')
  const [run, setRun] = useState<Run | null>(initialCachedRun)
  const [history, setHistory] = useState<Turn[]>(() => toTurns(initialCachedRun?.history))
  const [source, setSource] = useState<'adzuna' | 'sample'>(
    initialCachedRun?.source ?? initialComposer?.source ?? 'adzuna',
  )
  const [draft, setDraft] = useState(initialComposer?.draft ?? '')
  const [manualDraft, setManualDraft] = useState<ManualIntakeDraft>(() => loadManualDraft())
  const [showOptions, setShowOptions] = useState(initialComposer?.showOptions ?? false)
  const [seniority, setSeniority] = useState(initialComposer?.seniority ?? '')
  const [workArrangement, setWorkArrangement] = useState(initialComposer?.workArrangement ?? '')
  const [preferredCurrency, setPreferredCurrency] = useState(initialComposer?.preferredCurrency ?? '')
  const [savedPrefs, setSavedPrefs] = useState<UserPreferences>({})
  const [recentThreads, setRecentThreads] = useState<ThreadSummary[]>([])
  const [showHistory, setShowHistory] = useState(false)
  const [llmConfig, setLlmConfig] = useState<LlmConfig | null>(() => loadLlmConfig())
  const [showApiKeyModal, setShowApiKeyModal] = useState(false)
  const [serverLlmInfo, setServerLlmInfo] = useState<ServerLlmInfo>({
    configured: null,
    defaultModel: 'zai-org/GLM-5.3-Flash',
    defaultBaseUrl: 'https://api.tokenfactory.us-north1.nebius.com/v1',
  })
  const [restoring, setRestoring] = useState(() => Boolean(initialThreadId && !initialCachedRun))
  const [restoreNotice, setRestoreNotice] = useState<string | null>(null)
  const [activeArtifactId, setActiveArtifactId] = useState<string | null>(
    () => initialArtifactUi?.activeArtifactId
      ?? initialCachedRun?.active_artifact_id
      ?? initialArtifacts[initialArtifacts.length - 1]?.id
      ?? null,
  )
  const [panelOpen, setPanelOpen] = useState<boolean>(
    () => initialArtifactUi?.panelOpen ?? initialArtifacts.length > 0,
  )
  const [streaming, setStreaming] = useState(false)
  const [streamError, setStreamError] = useState<string | null>(null)
  const [streamEvents, setStreamEvents] = useState<StreamProgressEvent[]>([])
  const [streamSamples, setStreamSamples] = useState<StreamJobSample[]>([])
  const knownArtifactCount = useRef(initialArtifacts.length)
  const streamAbortRef = useRef<AbortController | null>(null)
  const input = useRef<HTMLTextAreaElement>(null)
  const question = run?.questions[0]

  async function refreshPreferences(applyToDraft: boolean) {
    try {
      const response = await fetch('/api/preferences', {
        headers: { 'X-User-Id': getUserId() },
      })
      if (!response.ok) return
      const prefs = (await response.json()) as UserPreferences
      setSavedPrefs(prefs)
      if (applyToDraft) {
        if (prefs.preferred_currency) setPreferredCurrency(prev => prev || prefs.preferred_currency || '')
        if (prefs.work_arrangement) setWorkArrangement(prev => prev || prefs.work_arrangement || '')
      }
    } catch {
      // Optional preference memory should never block the app.
    }
  }

  async function refreshRecentThreads() {
    try {
      const response = await fetch('/api/runs', {
        headers: { 'X-User-Id': getUserId() },
      })
      if (!response.ok) return
      const items = (await response.json()) as ThreadSummary[]
      setRecentThreads(items)
    } catch {
      // Optional thread history should never block the app.
    }
  }

  function hydrateRun(restored: Run, options?: { forceOpenArtifact?: boolean }) {
    const forceOpenArtifact = options?.forceOpenArtifact ?? false
    setRun(restored)
    setSource(restored.source)
    syncThreadIdToUrl(restored.thread_id)
    saveActiveThreadId(restored.thread_id)
    saveCachedRun(restored.thread_id, restored)
    const restoredTurns = toTurns(restored.history)
    setHistory(restoredTurns.length ? restoredTurns : [{ from: 'assistant', text: 'Restored saved run.' }])
    const restoredArtifacts = restored.artifacts ?? []
    knownArtifactCount.current = restoredArtifacts.length
    const savedUi = loadArtifactUi(restored.thread_id)
    const resolvedArtifactId = (
      savedUi?.activeArtifactId && restoredArtifacts.some(item => item.id === savedUi.activeArtifactId)
        ? savedUi.activeArtifactId
        : restored.active_artifact_id ?? restoredArtifacts[restoredArtifacts.length - 1]?.id ?? null
    )
    setActiveArtifactId(resolvedArtifactId)
    setPanelOpen(
      restoredArtifacts.length > 0
        ? (forceOpenArtifact ? true : (savedUi?.panelOpen ?? true))
        : false,
    )
  }

  function applyRunSuccess(response: Run) {
    setRun(response)
    setSource(response.source)
    setDraft('')
    setManualDraft({ ...EMPTY_MANUAL_DRAFT })
    clearComposerDraft()
    clearManualDraft()
    if (response.status !== 'needs_approval') {
      clearPlanDraft(response.thread_id)
    }
    setRestoreNotice(null)
    syncThreadIdToUrl(response.thread_id)
    saveActiveThreadId(response.thread_id)
    saveCachedRun(response.thread_id, response)
    const serverTurns = toTurns(response.history)
    if (serverTurns.length) {
      setHistory(serverTurns)
    } else {
      const prompts = response.questions.map(question => question.prompt)
      if (prompts.length) {
        setHistory(previous => [...previous, { from: 'assistant', text: prompts.join(' ') }])
      }
    }
    const artifactList = response.artifacts ?? []
    if (artifactList.length > knownArtifactCount.current) {
      knownArtifactCount.current = artifactList.length
      const newestId = response.active_artifact_id ?? artifactList[artifactList.length - 1]?.id ?? null
      setActiveArtifactId(newestId)
      setPanelOpen(true)
      saveArtifactUi(response.thread_id, { activeArtifactId: newestId, panelOpen: true })
    } else if (response.active_artifact_id && !activeArtifactId) {
      setActiveArtifactId(response.active_artifact_id)
    }
    void refreshRecentThreads()
    if (response.status === 'completed') {
      void refreshPreferences(false)
    }
  }

  const submitting = useRef(false)
  const mutation = useMutation({
    mutationFn: submitRun,
    onSettled() { submitting.current = false },
    retry: false,
    onSuccess: applyRunSuccess,
  })
  const busy = mutation.isPending || streaming
  const started = history.length > 0 || Boolean(run)
  const hasChatDraft = !run && draft.trim().length > 0
  const hasManualInput = !run && hasManualDraftValues(manualDraft)
  const artifacts = run?.artifacts ?? []
  const hasArtifacts = artifacts.length > 0
  const showArtifactPane = hasArtifacts && panelOpen
  const activeArtifact = artifacts.find(item => item.id === activeArtifactId) ?? artifacts[artifacts.length - 1] ?? null
  const activeOptionCount = [seniority.trim(), workArrangement, preferredCurrency].filter(Boolean).length
  const hasSavedPrefs = Boolean(
    savedPrefs.preferred_currency || savedPrefs.work_arrangement || savedPrefs.max_days,
  )

  useEffect(() => {
    saveComposerDraft({
      draft,
      source,
      showOptions,
      seniority,
      workArrangement,
      preferredCurrency,
    })
  }, [draft, source, showOptions, seniority, workArrangement, preferredCurrency])

  useEffect(() => {
    saveManualDraft(manualDraft)
  }, [manualDraft])

  useEffect(() => {
    if (run?.thread_id) {
      saveArtifactUi(run.thread_id, { activeArtifactId, panelOpen })
    }
  }, [run?.thread_id, activeArtifactId, panelOpen])

  useEffect(() => {
    const controller = new AbortController()

    async function initialize() {
      try {
        const response = await fetch('/api/health', { signal: controller.signal })
        if (!response.ok) throw new Error('Health request failed')

        const health = (await response.json()) as HealthResponse
        setConnection(health.status === 'ok' ? 'API connected' : 'API unavailable')
        if (typeof health.llm_configured === 'boolean') {
          const configured = health.llm_configured
          setServerLlmInfo(prev => ({
            configured,
            defaultModel: health.default_model || prev.defaultModel,
            defaultBaseUrl: health.default_base_url || prev.defaultBaseUrl,
          }))
          if (!configured && !loadLlmConfig() && !loadApiKeyPromptDismissed()) {
            setShowApiKeyModal(true)
          }
        }
      } catch {
        if (!controller.signal.aborted) setConnection('API unavailable')
      }

      try {
        const prefResponse = await fetch('/api/preferences', {
          signal: controller.signal,
          headers: { 'X-User-Id': getUserId() },
        })
        if (prefResponse.ok) {
          const prefs = (await prefResponse.json()) as UserPreferences
          setSavedPrefs(prefs)
          if (prefs.preferred_currency) setPreferredCurrency(prev => prev || prefs.preferred_currency || '')
          if (prefs.work_arrangement) setWorkArrangement(prev => prev || prefs.work_arrangement || '')
        }
      } catch {
        // Ignore preference fetch failure on startup.
      }

      try {
        const listResponse = await fetch('/api/runs', {
          signal: controller.signal,
          headers: { 'X-User-Id': getUserId() },
        })
        if (listResponse.ok) {
          setRecentThreads((await listResponse.json()) as ThreadSummary[])
        }
      } catch {
        // Ignore thread list failure on startup.
      }

      const threadId = getThreadIdFromUrl() ?? loadActiveThreadId()
      if (!threadId) {
        setRestoring(false)
        return
      }
      syncThreadIdToUrl(threadId)
      try {
        const runResponse = await fetch('/api/runs/' + encodeURIComponent(threadId), {
          signal: controller.signal,
          headers: { 'X-User-Id': getUserId() },
        })
        if (runResponse.ok) {
          const restored = (await runResponse.json()) as Run
          hydrateRun(restored)
          setRestoreNotice(null)
        } else if (runResponse.status === 404) {
          const cached = loadCachedRun<Run>(threadId)
          if (cached?.artifacts?.length) {
            setRestoreNotice('Showing your locally saved brief. The backend checkpoint was cleared on restart.')
          } else {
            syncThreadIdToUrl(null)
            saveActiveThreadId(null)
            clearCachedRun(threadId)
            setRun(null)
            setHistory([])
            setRestoreNotice('Previous run was not found. Configure DATABASE_URL for persistence across backend restarts.')
          }
        }
      } catch {
        if (!controller.signal.aborted && !loadCachedRun<Run>(threadId)) {
          setRestoreNotice('Could not restore the previous run right now.')
        }
      } finally {
        if (!controller.signal.aborted) setRestoring(false)
      }
    }

    void initialize()
    return () => {
      controller.abort()
      streamAbortRef.current?.abort()
    }
  }, [])

  useEffect(() => {
    if (!busy && !restoring && !showApiKeyModal && started && run?.status !== 'needs_approval') input.current?.focus()
  }, [busy, restoring, showApiKeyModal, started, run])

  async function approveWithStream(threadId: string, payload: Record<string, unknown>) {
    if (busy || submitting.current) return
    submitting.current = true
    streamAbortRef.current?.abort()
    const controller = new AbortController()
    streamAbortRef.current = controller
    mutation.reset()
    setStreamError(null)
    setStreamEvents([])
    setStreamSamples([])
    setStreaming(true)

    try {
      const response = await streamApproval<Run>({
        path: '/api/runs/' + encodeURIComponent(threadId) + '/approve/stream',
        payload,
        userId: getUserId(),
        extraHeaders: buildLlmHeaders(loadLlmConfig()),
        signal: controller.signal,
        onProgress(event) {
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
      applyRunSuccess(response)
    } catch (error) {
      if (error instanceof StreamUnavailableError) {
        try {
          const response = await submitRun({
            path: '/api/runs/' + encodeURIComponent(threadId) + '/approve',
            payload,
            signal: controller.signal,
          })
          applyRunSuccess(response)
        } catch (fallbackError) {
          if (!(fallbackError instanceof DOMException && fallbackError.name === 'AbortError')) {
            setStreamError(fallbackError instanceof Error ? fallbackError.message : 'Search failed.')
          }
        }
      } else if (!(error instanceof DOMException && error.name === 'AbortError')) {
        setStreamError(error instanceof Error ? error.message : 'Search failed.')
      }
    } finally {
      if (streamAbortRef.current === controller) {
        streamAbortRef.current = null
      }
      setStreaming(false)
      submitting.current = false
    }
  }

  function send(overrideText?: string) {
    const text = (overrideText ?? draft).trim()
    if (!text || busy || submitting.current || (!run && hasManualInput)) return
    submitting.current = true
    setStreamError(null)

    let path = '/api/runs'
    let payload: Record<string, unknown>
    if (!run) {
      payload = {
        message: text,
        source,
        ...(seniority.trim() ? { seniority: seniority.trim() } : {}),
        ...(workArrangement ? { work_arrangement: workArrangement } : {}),
        ...(preferredCurrency ? { preferred_currency: preferredCurrency } : {}),
      }
    } else if (run.status === 'completed') {
      path = '/api/runs/' + encodeURIComponent(run.thread_id) + '/followup'
      payload = {
        message: text,
        request_id: mutation.isError && mutation.variables?.path === path
          && mutation.variables.payload.message === text
          && mutation.variables.payload.active_artifact_id === activeArtifact?.id
          ? mutation.variables.payload.request_id : makeId(),
        ...(activeArtifact ? { active_artifact_id: activeArtifact.id } : {}),
      }
    } else {
      path = '/api/runs/' + encodeURIComponent(run.thread_id) + '/resume'
      payload = { message: text }
    }

    setHistory(previous => {
      const turns = mutation.isError ? previous.slice(0, -1) : previous
      return [...turns, { from: 'user', text }]
    })
    mutation.mutate({ path, payload })
  }

  function submitManual() {
    if (busy || submitting.current || hasChatDraft) return
    const role = manualDraft.role.trim()
    const location = manualDraft.location.trim()
    if (!role && !location) return
    submitting.current = true
    setStreamError(null)

    const effectiveCurrency = manualDraft.preferredCurrency
    const effectiveArrangement = manualDraft.workArrangement
    const effectiveSeniority = manualDraft.seniority.trim()
    const payload: Record<string, unknown> = {
      source,
      ...(role ? { role } : {}),
      ...(location ? { location } : {}),
      ...(manualDraft.country ? { country: manualDraft.country } : {}),
      ...(effectiveSeniority ? { seniority: effectiveSeniority } : {}),
      ...(effectiveArrangement ? { work_arrangement: effectiveArrangement } : {}),
      ...(effectiveCurrency ? { preferred_currency: effectiveCurrency } : {}),
    }

    const baseText = role && location
      ? `${role} in ${location}`
      : (role || `Jobs in ${location}`)
    const extras = [
      manualDraft.country ? manualDraft.country.toUpperCase() : null,
      effectiveSeniority || null,
      effectiveArrangement || null,
      effectiveCurrency || null,
    ].filter(Boolean)
    const turnText = extras.length ? `${baseText} (${extras.join(', ')})` : baseText

    setHistory(previous => {
      const turns = mutation.isError ? previous.slice(0, -1) : previous
      return [...turns, { from: 'user', text: turnText }]
    })
    mutation.mutate({ path: '/api/runs', payload })
  }

  function clearManual() {
    setManualDraft({ ...EMPTY_MANUAL_DRAFT })
    clearManualDraft()
  }

  function retryLastMutation() {
    if (busy || submitting.current || !mutation.variables) return
    submitting.current = true
    setStreamError(null)
    mutation.mutate(mutation.variables)
  }

  function openArtifact(artifactId: string) {
    setActiveArtifactId(artifactId)
    setPanelOpen(true)
  }

  async function openSavedThread(threadId: string) {
    setShowHistory(false)
    if (threadId === run?.thread_id) return
    streamAbortRef.current?.abort()
    setStreaming(false)
    setStreamError(null)
    setStreamEvents([])
    setStreamSamples([])
    setRestoring(true)
    setRestoreNotice(null)
    mutation.reset()
    try {
      const response = await fetch('/api/runs/' + encodeURIComponent(threadId), {
        headers: { 'X-User-Id': getUserId() },
      })
      if (response.ok) {
        const restored = (await response.json()) as Run
        hydrateRun(restored, { forceOpenArtifact: true })
      } else {
        setRestoreNotice('Could not load that saved run.')
      }
    } catch {
      setRestoreNotice('Could not load that saved run right now.')
    } finally {
      setRestoring(false)
    }
  }

  function reset() {
    streamAbortRef.current?.abort()
    setStreaming(false)
    setStreamError(null)
    setStreamEvents([])
    setStreamSamples([])
    mutation.reset()
    syncThreadIdToUrl(null)
    saveActiveThreadId(null)
    clearComposerDraft()
    clearManualDraft()
    if (run?.thread_id) {
      clearPlanDraft(run.thread_id)
    }
    setRun(null)
    setHistory([])
    setSource('adzuna')
    setDraft('')
    setManualDraft({ ...EMPTY_MANUAL_DRAFT })
    setSeniority('')
    setWorkArrangement(savedPrefs.work_arrangement ?? '')
    setPreferredCurrency(savedPrefs.preferred_currency ?? '')
    setRestoreNotice(null)
    setActiveArtifactId(null)
    setPanelOpen(false)
    setShowHistory(false)
    knownArtifactCount.current = 0
    void refreshPreferences(true)
  }

  async function clearSavedPreferences() {
    try {
      await fetch('/api/preferences', {
        method: 'DELETE',
        headers: { 'X-User-Id': getUserId() },
      })
    } catch {
      // Ignore network failure while clearing local UI values.
    }
    setSavedPrefs({})
    setWorkArrangement('')
    setPreferredCurrency('')
  }

  function handleSaveApiKey(nextConfig: LlmConfig) {
    saveLlmConfig(nextConfig)
    setLlmConfig(nextConfig)
    setShowApiKeyModal(false)
  }

  function handleClearApiKey() {
    clearLlmConfig()
    setLlmConfig(null)
    setShowApiKeyModal(false)
  }

  function handleCloseApiKeyModal() {
    if (!llmConfig) {
      saveApiKeyPromptDismissed()
    }
    setShowApiKeyModal(false)
  }

  const artifactMap = new Map(artifacts.map(item => [item.id, item]))
  const hasLinkedArtifactTurn = history.some(turn => Boolean(turn.artifact_id && artifactMap.has(turn.artifact_id)))
  const followUpSuggestions = run?.status === 'completed'
    ? [
      'Draft a short client update email',
      'Which employers are hiring most?',
      'Explain the confidence ratings',
      artifacts.length > 1
        ? 'Compare all briefs in this thread'
        : `Compare with ${activeArtifact?.brief.location.toLowerCase() === 'austin' ? 'Dallas' : 'Austin'}`,
    ]
    : []

  return (
    <>
      <header className="topbar">
        <div className="brand"><Radar size={26} />Talent Market Scout</div>
        <div className="actions">
          <span role="status" className="connection" data-connected={connection === 'API connected'}>
            <span />{connection}
          </span>
          <button
            type="button"
            className="api-key-btn"
            data-active={Boolean(llmConfig?.apiKey)}
            data-missing={serverLlmInfo.configured === false && !llmConfig?.apiKey}
            onClick={() => setShowApiKeyModal(true)}
          >
            <KeyRound size={15} aria-hidden="true" />
            {llmConfig?.apiKey ? 'Custom Key' : 'API Key'}
            <span className="api-key-dot" aria-hidden="true" />
          </button>
          {recentThreads.length > 0 && (
            <div className="history-menu">
              <button
                type="button"
                aria-expanded={showHistory}
                onClick={() => setShowHistory(prev => !prev)}
              >
                <History size={15} aria-hidden="true" />
                Saved ({recentThreads.length})
              </button>
              {showHistory && (
                <div className="history-popover" role="menu" aria-label="Saved research runs">
                  {recentThreads.map(item => (
                    <button
                      key={item.thread_id}
                      type="button"
                      role="menuitem"
                      className="history-item"
                      data-active={item.thread_id === run?.thread_id}
                      onClick={() => void openSavedThread(item.thread_id)}
                    >
                      <strong>{item.title}</strong>
                      <span>
                        {item.artifact_count > 0
                          ? `${item.artifact_count} brief${item.artifact_count === 1 ? '' : 's'}`
                          : item.status.replace('_', ' ')}
                        {' · '}
                        {item.source === 'adzuna' ? 'Live' : 'Sample'}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
          {hasArtifacts && !panelOpen && (
            <button type="button" className="artifact-reopen" onClick={() => setPanelOpen(true)}>
              <PanelRightOpen size={16} aria-hidden="true" />
              Artifact{activeArtifact ? ` (v${activeArtifact.version})` : ''}
            </button>
          )}
          {started && <button disabled={busy} onClick={reset}><Plus size={16} /> New chat</button>}
        </div>
      </header>
      <div className={showArtifactPane ? 'workspace has-artifact' : 'workspace'}>
        <main className={started || restoring ? 'chat-pane active' : 'chat-pane welcome'}>
          {restoring ? (
            <div className="messages">
              <AIMessage from="assistant"><AILoader label="Restoring saved run" /></AIMessage>
            </div>
          ) : started ? (
            <AIConversation contentKey={history.length + ':' + mutation.status + ':' + artifacts.length}>
              <div className="messages" role="log" aria-label="Market research conversation">
                {history.map((turn, index) => {
                  const linkedArtifact = turn.artifact_id ? artifactMap.get(turn.artifact_id) : undefined
                  return (
                    <AIMessage key={index} from={turn.from}>
                      <div className="turn-text">{turn.text}</div>
                      {linkedArtifact && (
                        <ArtifactCard
                          artifact={linkedArtifact}
                          active={activeArtifact?.id === linkedArtifact.id}
                          panelOpen={panelOpen}
                          onOpen={openArtifact}
                        />
                      )}
                    </AIMessage>
                  )
                })}
                {!hasLinkedArtifactTurn && activeArtifact && (
                  <AIMessage from="assistant">
                    <ArtifactCard
                      artifact={activeArtifact}
                      active
                      panelOpen={panelOpen}
                      onOpen={openArtifact}
                    />
                  </AIMessage>
                )}
                {run?.notices.map(notice => <p key={notice} className="run-notice">{notice}</p>)}
                {run?.status === 'needs_approval' && (
                  <AIMessage from="assistant">
                    <PlanEditor
                      key={run.thread_id + ':' + run.search_plan.titles.join('|') + ':' + run.search_plan.location + ':' + run.search_plan.max_days}
                      threadId={run.thread_id}
                      plan={run.search_plan}
                      busy={busy}
                      error={streamError ?? mutation.error?.message}
                      streamEvents={streamEvents}
                      streamSamples={streamSamples}
                      onApprove={payload => void approveWithStream(run.thread_id, payload)}
                      onOpenApiKey={() => setShowApiKeyModal(true)}
                    />
                  </AIMessage>
                )}
                {busy && run?.status !== 'needs_approval' && (
                  <AIMessage from="assistant">
                    <AILoader label={
                      run?.status === 'completed'
                        ? 'Checking evidence & routing follow-up'
                        : source === 'sample'
                          ? 'Analyzing sample postings'
                          : 'Reading your request'
                    } />
                  </AIMessage>
                )}
              </div>
            </AIConversation>
          ) : (
            <div className="intro">
              <div className="orb" aria-hidden="true" />
              <h1>Which market should we scout?</h1>
              <p>Describe who you’re hiring and where. Review the search plan before I check live postings.</p>
            </div>
          )}
          {restoring || run?.status === 'needs_approval' ? null : (
            <div className="compose-area">
              {restoreNotice && <p className="run-notice restore-notice">{restoreNotice}</p>}
              {run?.status === 'needs_clarification' && run.questions[0]?.choices?.length ? (
                <div className="followup-chips" aria-label="Clarification options">
                  {run.questions[0].choices.map(choice => (
                    <button type="button" className="followup-chip" key={choice}
                      disabled={busy} onClick={() => send(choice)}>{choice}</button>
                  ))}
                </div>
              ) : null}
              {mutation.isError && (
                <div className="error-banner" role="alert">
                  <span className="error-banner-text">{mutation.error.message}</span>
                  <div className="error-banner-actions">
                    <button
                      type="button"
                      className="retry-btn"
                      disabled={busy || !mutation.variables}
                      onClick={retryLastMutation}
                    >
                      <RotateCcw size={14} aria-hidden="true" />
                      Retry
                    </button>
                    {/llm failed|api key/i.test(mutation.error.message) && (
                      <button
                        type="button"
                        className="retry-btn"
                        disabled={busy}
                        onClick={() => setShowApiKeyModal(true)}
                      >
                        <KeyRound size={14} aria-hidden="true" />
                        API Key
                      </button>
                    )}
                  </div>
                </div>
              )}
              {followUpSuggestions.length > 0 && !busy && (
                <div className="followup-chips" aria-label="Suggested follow-ups">
                  {followUpSuggestions.map(chip => (
                    <button
                      key={chip}
                      type="button"
                      className="followup-chip"
                      onClick={() => send(chip)}
                    >
                      {chip}
                    </button>
                  ))}
                </div>
              )}
              <form
                className="composer"
                data-locked={!run && hasManualInput}
                onSubmit={event => { event.preventDefault(); send() }}
              >
                {!run && hasManualInput && (
                  <div className="intake-lock-bar" role="status">
                    <span>
                      <Lock size={13} aria-hidden="true" />
                      Manual form is active — clear it to describe in chat.
                    </span>
                    <button type="button" disabled={busy} onClick={clearManual}>
                      Clear manual form
                    </button>
                  </div>
                )}
                <textarea
                  ref={input}
                  aria-label={
                    question?.prompt
                      ?? (run?.status === 'completed' ? 'Ask a follow-up or refine the search' : 'Hiring request')
                  }
                  placeholder={
                    question
                      ? 'Type your answer…'
                      : !run && hasManualInput
                        ? 'Clear the manual form below to describe your hiring need here…'
                        : run?.status === 'completed'
                          ? 'Ask about this brief, draft a client email, or refine the search…'
                          : 'Try “Data Analyst in Bangalore”'
                  }
                  rows={2}
                  maxLength={2000}
                  value={draft}
                  disabled={busy || (!run && hasManualInput)}
                  onChange={event => setDraft(event.target.value)}
                  onKeyDown={event => {
                    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                      event.preventDefault()
                      send()
                    }
                  }}
                />
                {!run && showOptions && !hasManualInput && (
                  <div className="options-panel" aria-label="Optional hiring preferences">
                    <label>Seniority
                      <input
                        placeholder="e.g. Senior, Mid-level"
                        value={seniority}
                        maxLength={100}
                        disabled={busy}
                        onChange={event => setSeniority(event.target.value)}
                      />
                    </label>
                    <label>Work arrangement
                      <select
                        value={workArrangement}
                        disabled={busy}
                        onChange={event => setWorkArrangement(event.target.value)}
                      >
                        <option value="">Any</option>
                        <option value="remote">Remote</option>
                        <option value="hybrid">Hybrid</option>
                        <option value="onsite">On-site</option>
                      </select>
                    </label>
                    <label>Preferred currency
                      <select
                        value={preferredCurrency}
                        disabled={busy}
                        onChange={event => setPreferredCurrency(event.target.value)}
                      >
                        <option value="">Market default</option>
                        {CURRENCIES.map(code => <option key={code} value={code}>{code}</option>)}
                      </select>
                    </label>
                  </div>
                )}
                <div className="toolbar">
                  <div className="toolbar-left">
                    <label className="source">
                      {source === 'adzuna' ? <Globe2 size={16} /> : <Database size={16} />}
                      {source === 'adzuna' ? 'Live Adzuna search' : 'Sample postings'}
                      {!run && <ChevronDown size={14} />}
                      <select aria-label="Data source" disabled={busy || !!run} value={source}
                        onChange={event => setSource(event.target.value as 'adzuna' | 'sample')}>
                        <option value="adzuna">Live Adzuna search</option>
                        <option value="sample">Sample postings</option>
                      </select>
                    </label>
                    {!run && (
                      <button
                        type="button"
                        className="options-toggle"
                        aria-expanded={showOptions}
                        disabled={busy || hasManualInput}
                        onClick={() => setShowOptions(prev => !prev)}
                      >
                        <SlidersHorizontal size={14} aria-hidden="true" />
                        Options{activeOptionCount > 0 ? ` (${activeOptionCount})` : ''}
                      </button>
                    )}
                    {!run && hasSavedPrefs && (
                      <button
                        type="button"
                        className="pref-reset"
                        title="Clear remembered cross-run preferences"
                        onClick={() => void clearSavedPreferences()}
                      >
                        Remembered: {[
                          savedPrefs.preferred_currency,
                          savedPrefs.work_arrangement,
                          savedPrefs.max_days ? `${savedPrefs.max_days}d` : null,
                        ].filter(Boolean).join(' · ')} ×
                      </button>
                    )}
                  </div>
                  <button
                    type="submit"
                    className="send"
                    aria-label="Send message"
                    disabled={busy || (!run && hasManualInput) || !draft.trim()}
                  >
                    <ArrowUp size={21} />
                  </button>
                </div>
              </form>
              {!started && (
                <>
                  <AISuggestions
                    disabled={busy || hasManualInput}
                    onSelect={value => {
                      setDraft(value)
                      input.current?.focus()
                    }}
                  />
                  <ManualIntakeForm
                    value={manualDraft}
                    source={source}
                    busy={busy}
                    lockedByChat={hasChatDraft}
                    rememberedCurrency={savedPrefs.preferred_currency}
                    rememberedArrangement={savedPrefs.work_arrangement}
                    onChange={setManualDraft}
                    onClear={clearManual}
                    onClearChat={() => {
                      setDraft('')
                      input.current?.focus()
                    }}
                    onSubmit={submitManual}
                  />
                </>
              )}
            </div>
          )}
        </main>
        {showArtifactPane && (
          <ArtifactPanel
            artifacts={artifacts}
            activeArtifactId={activeArtifactId}
            onSelect={setActiveArtifactId}
            onClose={() => setPanelOpen(false)}
          />
        )}
      </div>
      <ApiKeyModal
        open={showApiKeyModal}
        initialConfig={llmConfig}
        serverConfigured={serverLlmInfo.configured}
        serverDefaultModel={serverLlmInfo.defaultModel}
        serverDefaultBaseUrl={serverLlmInfo.defaultBaseUrl}
        onSave={handleSaveApiKey}
        onClear={handleClearApiKey}
        onClose={handleCloseApiKeyModal}
      />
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
