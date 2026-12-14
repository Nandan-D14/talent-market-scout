import { readJson, removeKey, writeJson } from './local'

const LLM_CONFIG_KEY = 'tms_llm_config'
const API_KEY_PROMPT_DISMISSED_KEY = 'tms_api_key_prompt_dismissed'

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
