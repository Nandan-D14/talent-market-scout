import { Eye, EyeOff, KeyRound, ShieldCheck, Trash2, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { LLM_PRESETS, type LlmConfig, type LlmProviderId } from '../lib/storage/llm'

const PROVIDER_ORDER: LlmProviderId[] = ['nebius', 'openai', 'openrouter', 'gemini', 'custom']

type ApiKeyModalProps = {
  open: boolean
  initialConfig: LlmConfig | null
  serverConfigured: boolean | null
  serverDefaultModel: string
  serverDefaultBaseUrl: string
  onSave: (config: LlmConfig) => void
  onClear: () => void
  onClose: () => void
}

function defaultForProvider(
  provider: LlmProviderId,
  serverDefaultModel: string,
  serverDefaultBaseUrl: string,
): { model: string; baseUrl: string } {
  if (provider === 'nebius') {
    return {
      model: serverDefaultModel || LLM_PRESETS.nebius.model,
      baseUrl: serverDefaultBaseUrl || LLM_PRESETS.nebius.baseUrl,
    }
  }
  return {
    model: LLM_PRESETS[provider].model,
    baseUrl: LLM_PRESETS[provider].baseUrl,
  }
}

export function ApiKeyModal({
  open,
  initialConfig,
  serverConfigured,
  serverDefaultModel,
  serverDefaultBaseUrl,
  onSave,
  onClear,
  onClose,
}: ApiKeyModalProps) {
  const [provider, setProvider] = useState<LlmProviderId>('nebius')
  const [apiKey, setApiKey] = useState('')
  const [model, setModel] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [showKey, setShowKey] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const keyInputRef = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!open) return
    const nextProvider = initialConfig?.provider ?? 'nebius'
    const fallback = defaultForProvider(nextProvider, serverDefaultModel, serverDefaultBaseUrl)
    setProvider(nextProvider)
    setApiKey(initialConfig?.apiKey ?? '')
    setModel(initialConfig?.model || fallback.model)
    setBaseUrl(initialConfig?.baseUrl || fallback.baseUrl)
    setShowKey(false)
    setError(null)
    window.setTimeout(() => keyInputRef.current?.focus(), 0)
  }, [open, initialConfig, serverDefaultModel, serverDefaultBaseUrl])

  useEffect(() => {
    if (!open) return
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [open, onClose])

  if (!open) return null

  function selectProvider(nextProvider: LlmProviderId) {
    const defaults = defaultForProvider(nextProvider, serverDefaultModel, serverDefaultBaseUrl)
    setProvider(nextProvider)
    setModel(defaults.model)
    setBaseUrl(defaults.baseUrl)
    setError(null)
  }

  function handleSubmit(event: React.FormEvent) {
    event.preventDefault()
    const trimmedKey = apiKey.trim()
    const trimmedModel = model.trim()
    const trimmedUrl = baseUrl.trim().replace(/\/+$/, '')

    if (!trimmedKey) {
      setError('Enter an API key, or clear saved key to use the server default.')
      return
    }
    if (trimmedUrl) {
      let validHttps = false
      try {
        const parsed = new URL(trimmedUrl)
        validHttps = parsed.protocol === 'https:' && Boolean(parsed.hostname)
      } catch {
        validHttps = false
      }
      if (!validHttps) {
        setError('Base URL must be a valid https:// URL.')
        return
      }
    }
    if (provider === 'custom' && (!trimmedUrl || !trimmedModel)) {
      setError('Custom provider requires both an https:// Base URL and a Model ID.')
      return
    }

    onSave({
      provider,
      apiKey: trimmedKey,
      model: trimmedModel,
      baseUrl: trimmedUrl,
    })
  }

  const statusText = initialConfig?.apiKey
    ? `Custom ${LLM_PRESETS[initialConfig.provider].label} key active (${initialConfig.model || 'default model'})`
    : serverConfigured === true
      ? `I have added my API credentials for testing purposes (${serverDefaultModel || LLM_PRESETS.nebius.model}) — you can run directly or enter your own key below.`
      : serverConfigured === false
        ? 'No server LLM key configured — add your API key for LLM-powered analysis'
        : 'Checking server key status…'

  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={event => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div
        className="modal-card"
        role="dialog"
        aria-modal="true"
        aria-labelledby="api-key-modal-title"
      >
        <div className="modal-head">
          <div className="modal-title-wrap">
            <KeyRound size={18} className="panel-icon" aria-hidden="true" />
            <div>
              <h2 id="api-key-modal-title">LLM API Key</h2>
              <p>Use your own OpenAI-compatible API key for this browser session.</p>
            </div>
          </div>
          <button type="button" className="modal-close" aria-label="Close API key dialog" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="modal-status" data-missing={serverConfigured === false && !initialConfig?.apiKey}>
          <span>{statusText}</span>
        </div>

        <form onSubmit={handleSubmit} className="modal-form">
          <div className="modal-section">
            <span className="modal-label">Provider preset</span>
            <div className="provider-pills" role="group" aria-label="LLM provider preset">
              {PROVIDER_ORDER.map(item => (
                <button
                  key={item}
                  type="button"
                  className="provider-pill"
                  data-active={provider === item}
                  onClick={() => selectProvider(item)}
                >
                  {LLM_PRESETS[item].label}
                </button>
              ))}
            </div>
          </div>

          <label className="modal-field">
            <span className="modal-label">API key</span>
            <div className="key-input-row">
              <input
                ref={keyInputRef}
                type={showKey ? 'text' : 'password'}
                value={apiKey}
                onChange={event => {
                  setApiKey(event.target.value)
                  setError(null)
                }}
                placeholder={`Paste your ${LLM_PRESETS[provider].label} API key`}
                autoComplete="off"
                spellCheck={false}
              />
              <button
                type="button"
                className="key-toggle"
                aria-label={showKey ? 'Hide API key' : 'Show API key'}
                onClick={() => setShowKey(prev => !prev)}
              >
                {showKey ? <EyeOff size={15} /> : <Eye size={15} />}
              </button>
            </div>
          </label>

          <div className="modal-fields">
            <label className="modal-field">
              <span className="modal-label">Model ID</span>
              <input
                type="text"
                value={model}
                onChange={event => {
                  setModel(event.target.value)
                  setError(null)
                }}
                placeholder={LLM_PRESETS[provider].model || 'e.g. gpt-4o-mini'}
                spellCheck={false}
              />
            </label>

            <label className="modal-field">
              <span className="modal-label">Base URL (https://)</span>
              <input
                type="url"
                value={baseUrl}
                onChange={event => {
                  setBaseUrl(event.target.value)
                  setError(null)
                }}
                placeholder={LLM_PRESETS[provider].baseUrl || 'https://api.example.com/v1'}
                spellCheck={false}
              />
            </label>
          </div>

          <p className="modal-note">
            <ShieldCheck size={14} aria-hidden="true" />
            Stored only in this browser and sent per request via HTTP headers — never saved on the server or written to exports.
          </p>

          {error && <p className="modal-error" role="alert">{error}</p>}

          <div className="modal-actions">
            {initialConfig?.apiKey && (
              <button type="button" className="danger-ghost" onClick={onClear}>
                <Trash2 size={14} aria-hidden="true" />
                Clear saved key
              </button>
            )}
            <div className="modal-actions-right">
              <button type="button" onClick={onClose}>Cancel</button>
              <button type="submit" className="primary-btn">Save key</button>
            </div>
          </div>
        </form>
      </div>
    </div>
  )
}
