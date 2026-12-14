const ACTIVE_THREAD_KEY = 'tms_active_thread_id'
const COMPOSER_DRAFT_KEY = 'tms_composer_draft'
const MANUAL_DRAFT_KEY = 'tms_manual_draft'
const LLM_CONFIG_KEY = 'tms_llm_config'
const API_KEY_PROMPT_DISMISSED_KEY = 'tms_api_key_prompt_dismissed'
const RUN_CACHE_PREFIX = 'tms_run_cache:'
const PLAN_DRAFT_PREFIX = 'tms_plan_draft:'
const ARTIFACT_UI_PREFIX = 'tms_artifact_ui:'

export type LlmProviderId = 'nebius' | 'openai' | 'openrouter' | 'gemini' | 'custom'

export type LlmConfig = {
  provider: LlmProviderId
  apiKey: string
  model: string
  baseUrl: string
}

export const LLM_PRESETS: Record<LlmProviderId, { label: string; baseUrl: string; model: string }> = {
  nebius: {
    label: 'Nebius',
    baseUrl: 'https://api.tokenfactory.us-north1.nebius.com/v1',
    model: 'zai-org/GLM-5.3-Flash',
  },
  openai: {
    label: 'OpenAI',
    baseUrl: 'https://api.openai.com/v1',
    model: 'gpt-4o-mini',
  },
  openrouter: {
    label: 'OpenRouter',
    baseUrl: 'https://openrouter.ai/api/v1',
    model: 'openai/gpt-4o-mini',
  },
  gemini: {
    label: 'Google Gemini',
    baseUrl: 'https://generativelanguage.googleapis.com/v1beta/openai',
    model: 'gemini-2.5-flash',
  },
  custom: {
    label: 'Custom',
    baseUrl: '',
    model: '',
  },
}

export type ComposerDraft = {
  draft: string
  source: 'adzuna' | 'sample'
  showOptions: boolean
  seniority: string
  workArrangement: string
  preferredCurrency: string
}

export type ManualIntakeDraft = {
  role: string
  location: string
  country: string
  seniority: string
  workArrangement: string
  preferredCurrency: string
}

export const EMPTY_MANUAL_DRAFT: ManualIntakeDraft = {
  role: '',
  location: '',
  country: '',
  seniority: '',
  workArrangement: '',
  preferredCurrency: '',
}

export type PlanDraft = {
  titles: string[]
  location: string
  country: string
  maxDays: number
  seniority: string
  workArrangement: string
  preferredCurrency: string
}

export type ArtifactUiState = {
  activeArtifactId: string | null
  panelOpen: boolean
}

function readJson<T>(key: string): T | null {
  try {
    const raw = window.localStorage.getItem(key)
    if (!raw) return null
    return JSON.parse(raw) as T
  } catch {
    return null
  }
}

function writeJson(key: string, value: unknown): void {
  try {
    window.localStorage.setItem(key, JSON.stringify(value))
  } catch {
    // Ignore storage quota / privacy-mode errors.
  }
}

function removeKey(key: string): void {
  try {
    window.localStorage.removeItem(key)
  } catch {
    // Ignore storage errors.
  }
}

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

export function loadComposerDraft(): ComposerDraft | null {
  const data = readJson<Partial<ComposerDraft>>(COMPOSER_DRAFT_KEY)
  if (!data || typeof data !== 'object') return null
  return {
    draft: typeof data.draft === 'string' ? data.draft : '',
    source: data.source === 'sample' ? 'sample' : 'adzuna',
    showOptions: Boolean(data.showOptions),
    seniority: typeof data.seniority === 'string' ? data.seniority : '',
    workArrangement: typeof data.workArrangement === 'string' ? data.workArrangement : '',
    preferredCurrency: typeof data.preferredCurrency === 'string' ? data.preferredCurrency : '',
  }
}

export function saveComposerDraft(draft: ComposerDraft): void {
  writeJson(COMPOSER_DRAFT_KEY, draft)
}

export function clearComposerDraft(): void {
  removeKey(COMPOSER_DRAFT_KEY)
}

export function loadManualDraft(): ManualIntakeDraft {
  const data = readJson<Partial<ManualIntakeDraft>>(MANUAL_DRAFT_KEY)
  if (!data || typeof data !== 'object') return { ...EMPTY_MANUAL_DRAFT }
  return {
    role: typeof data.role === 'string' ? data.role : '',
    location: typeof data.location === 'string' ? data.location : '',
    country: typeof data.country === 'string' ? data.country : '',
    seniority: typeof data.seniority === 'string' ? data.seniority : '',
    workArrangement: typeof data.workArrangement === 'string' ? data.workArrangement : '',
    preferredCurrency: typeof data.preferredCurrency === 'string' ? data.preferredCurrency : '',
  }
}

export function saveManualDraft(draft: ManualIntakeDraft): void {
  writeJson(MANUAL_DRAFT_KEY, draft)
}

export function clearManualDraft(): void {
  removeKey(MANUAL_DRAFT_KEY)
}

export function loadPlanDraft(threadId: string): PlanDraft | null {
  const data = readJson<Partial<PlanDraft>>(PLAN_DRAFT_PREFIX + threadId)
  if (!data || typeof data !== 'object' || !Array.isArray(data.titles) || !data.titles.length) {
    return null
  }
  return {
    titles: data.titles.map(item => (typeof item === 'string' ? item : '')),
    location: typeof data.location === 'string' ? data.location : '',
    country: typeof data.country === 'string' ? data.country : 'us',
    maxDays: typeof data.maxDays === 'number' ? data.maxDays : 90,
    seniority: typeof data.seniority === 'string' ? data.seniority : '',
    workArrangement: typeof data.workArrangement === 'string' ? data.workArrangement : '',
    preferredCurrency: typeof data.preferredCurrency === 'string' ? data.preferredCurrency : '',
  }
}

export function savePlanDraft(threadId: string, draft: PlanDraft): void {
  writeJson(PLAN_DRAFT_PREFIX + threadId, draft)
}

export function clearPlanDraft(threadId: string): void {
  removeKey(PLAN_DRAFT_PREFIX + threadId)
}

export function loadArtifactUi(threadId: string): ArtifactUiState | null {
  const data = readJson<Partial<ArtifactUiState>>(ARTIFACT_UI_PREFIX + threadId)
  if (!data || typeof data !== 'object') return null
  return {
    activeArtifactId: typeof data.activeArtifactId === 'string' ? data.activeArtifactId : null,
    panelOpen: Boolean(data.panelOpen),
  }
}

export function saveArtifactUi(threadId: string, state: ArtifactUiState): void {
  writeJson(ARTIFACT_UI_PREFIX + threadId, state)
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

function isProviderId(value: unknown): value is LlmProviderId {
  return value === 'nebius' || value === 'openai' || value === 'openrouter' || value === 'gemini' || value === 'custom'
}

export function loadLlmConfig(): LlmConfig | null {
  const data = readJson<Partial<LlmConfig>>(LLM_CONFIG_KEY)
  if (!data || typeof data !== 'object') return null
  const apiKey = typeof data.apiKey === 'string' ? data.apiKey.trim() : ''
  if (!apiKey) return null
  const provider: LlmProviderId = isProviderId(data.provider) ? data.provider : 'custom'
  return {
    provider,
    apiKey,
    model: typeof data.model === 'string' ? data.model.trim() : '',
    baseUrl: typeof data.baseUrl === 'string' ? data.baseUrl.trim() : '',
  }
}

export function saveLlmConfig(config: LlmConfig): void {
  writeJson(LLM_CONFIG_KEY, {
    provider: config.provider,
    apiKey: config.apiKey.trim(),
    model: config.model.trim(),
    baseUrl: config.baseUrl.trim(),
  })
}

export function clearLlmConfig(): void {
  removeKey(LLM_CONFIG_KEY)
}

export function buildLlmHeaders(config: LlmConfig | null): Record<string, string> {
  const apiKey = config?.apiKey.trim()
  if (!apiKey) return {}
  const headers: Record<string, string> = { 'X-LLM-Api-Key': apiKey }
  const model = config?.model.trim()
  if (model) headers['X-LLM-Model'] = model
  const baseUrl = config?.baseUrl.trim()
  if (baseUrl) headers['X-LLM-Base-Url'] = baseUrl
  return headers
}

export function loadApiKeyPromptDismissed(): boolean {
  try {
    return window.sessionStorage.getItem(API_KEY_PROMPT_DISMISSED_KEY) === '1'
  } catch {
    return false
  }
}

export function saveApiKeyPromptDismissed(): void {
  try {
    window.sessionStorage.setItem(API_KEY_PROMPT_DISMISSED_KEY, '1')
  } catch {
    // Ignore storage errors.
  }
}
