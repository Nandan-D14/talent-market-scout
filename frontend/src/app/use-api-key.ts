import { useEffect, useState } from 'react'
import {
  clearLlmConfig,
  LLM_PRESETS,
  loadApiKeyPromptDismissed,
  loadLlmConfig,
  saveApiKeyPromptDismissed,
  saveLlmConfig,
  type LlmConfig,
} from '../lib/storage/llm'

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

export function useApiKey() {
  const [connection, setConnection] = useState('Checking API…')
  const [llmConfig, setLlmConfig] = useState<LlmConfig | null>(loadLlmConfig)
  const [showApiKeyModal, setShowApiKeyModal] = useState(false)
  const [serverLlmInfo, setServerLlmInfo] = useState<ServerLlmInfo>({
    configured: null,
    defaultModel: LLM_PRESETS.nebius.model,
    defaultBaseUrl: LLM_PRESETS.nebius.baseUrl,
  })

  useEffect(() => {
    const controller = new AbortController()
    async function checkBackend() {
      try {
        const response = await fetch('/api/health', { signal: controller.signal })
        if (!response.ok) throw new Error('Health request failed')

        const health = (await response.json()) as HealthResponse
        if (controller.signal.aborted) return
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
    }
    void checkBackend()
    return () => controller.abort()
  }, [])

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

  return {
    connection,
    llmConfig,
    serverLlmInfo,
    showApiKeyModal,
    openApiKeyModal: () => setShowApiKeyModal(true),
    handleSaveApiKey,
    handleClearApiKey,
    handleCloseApiKeyModal,
  }
}
