import { ArrowUp, Globe2, KeyRound, Lock, RotateCcw, SlidersHorizontal } from 'lucide-react'
import { useEffect, useRef } from 'react'
import type { BriefArtifact } from '../../reports/report-data'
import { CURRENCIES } from '../../runs/search-options'
import type { Run, UserPreferences } from '../../runs/types'
import type { useRunDrafts } from '../../runs/use-run-drafts'
import { ManualIntakeForm } from './manual-intake'
import { AISuggestions } from './smooth-ui'

type RunComposerProps = {
  run: Run | null
  busy: boolean
  started: boolean
  apiKeyModalOpen: boolean
  restoreNotice: string | null
  mutationError?: string
  canRetry: boolean
  hasChatDraft: boolean
  hasManualInput: boolean
  drafts: Pick<ReturnType<typeof useRunDrafts>, 'composer' | 'manualDraft' | 'updateComposer' | 'setManualDraft' | 'clearManual'>
  savedPrefs: UserPreferences
  activeArtifact: BriefArtifact | null
  artifactCount: number
  send: (text?: string) => void
  submitManual: () => void
  retryLastMutation: () => void
  clearSavedPreferences: () => Promise<void>
  onOpenApiKey: () => void
}

export function RunComposer({
  run, busy, started, apiKeyModalOpen, restoreNotice, mutationError, canRetry,
  hasChatDraft, hasManualInput, drafts, savedPrefs, activeArtifact, artifactCount,
  send, submitManual, retryLastMutation, clearSavedPreferences, onOpenApiKey,
}: RunComposerProps) {
  const { composer, manualDraft, updateComposer, setManualDraft, clearManual } = drafts
  const { draft, showOptions, seniority, workArrangement, preferredCurrency } = composer
  const input = useRef<HTMLTextAreaElement>(null)
  const question = run?.questions[0]
  const activeOptionCount = [seniority.trim(), workArrangement, preferredCurrency].filter(Boolean).length
  const hasSavedPrefs = Boolean(
    savedPrefs.preferred_currency || savedPrefs.work_arrangement || savedPrefs.max_days,
  )

  useEffect(() => {
    if (!busy && !apiKeyModalOpen && started) input.current?.focus()
  }, [busy, apiKeyModalOpen, run, started])

  const followUpSuggestions = run?.status === 'completed'
    ? [
      'Draft a short client update email',
      'Which employers are hiring most?',
      'Explain the confidence ratings',
      artifactCount > 1
        ? 'Compare all briefs in this thread'
        : `Compare with ${activeArtifact?.brief.location.toLowerCase() === 'austin' ? 'Dallas' : 'Austin'}`,
    ]
    : []

  return (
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
      {mutationError && (
        <div className="error-banner" role="alert">
          <span className="error-banner-text">{mutationError}</span>
          <div className="error-banner-actions">
            <button
              type="button"
              className="retry-btn"
              disabled={busy || !canRetry}
              onClick={retryLastMutation}
            >
              <RotateCcw size={14} aria-hidden="true" />
              Retry
            </button>
            {/llm failed|api key/i.test(mutationError) && (
              <button
                type="button"
                className="retry-btn"
                disabled={busy}
                onClick={() => onOpenApiKey()}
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
          onChange={event => updateComposer({ draft: event.target.value })}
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
                onChange={event => updateComposer({ seniority: event.target.value })}
              />
            </label>
            <label>Work arrangement
              <select
                value={workArrangement}
                disabled={busy}
                onChange={event => updateComposer({ workArrangement: event.target.value })}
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
                onChange={event => updateComposer({ preferredCurrency: event.target.value })}
              >
                <option value="">Market default</option>
                {CURRENCIES.map(code => <option key={code} value={code}>{code}</option>)}
              </select>
            </label>
          </div>
        )}
        <div className="toolbar">
          <div className="toolbar-left">
            <span className="source"><Globe2 size={16} /> Live Adzuna search</span>
            {!run && (
              <button
                type="button"
                className="options-toggle"
                aria-expanded={showOptions}
                disabled={busy || hasManualInput}
                onClick={() => updateComposer({ showOptions: !showOptions })}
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
              updateComposer({ draft: value })
              input.current?.focus()
            }}
          />
          <ManualIntakeForm
            value={manualDraft}
            busy={busy}
            lockedByChat={hasChatDraft}
            rememberedCurrency={savedPrefs.preferred_currency}
            rememberedArrangement={savedPrefs.work_arrangement}
            onChange={setManualDraft}
            onClear={clearManual}
            onClearChat={() => {
              updateComposer({ draft: '' })
              input.current?.focus()
            }}
            onSubmit={submitManual}
          />
        </>
      )}
    </div>
  )
}
