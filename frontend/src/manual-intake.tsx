import { ArrowRight, ClipboardList, Lock, RotateCcw } from 'lucide-react'
import { COUNTRIES, CURRENCIES } from './search-plan'
import type { ManualIntakeDraft } from './storage'

export type ManualIntakeProps = {
  value: ManualIntakeDraft
  source: 'adzuna' | 'sample'
  busy: boolean
  lockedByChat: boolean
  rememberedCurrency?: string | null
  rememberedArrangement?: string | null
  onChange: (next: ManualIntakeDraft) => void
  onClear: () => void
  onClearChat: () => void
  onSubmit: () => void
}

export function hasManualDraftValues(value: ManualIntakeDraft): boolean {
  return Boolean(
    value.role.trim()
    || value.location.trim()
    || value.country
    || value.seniority.trim()
    || value.workArrangement
    || value.preferredCurrency,
  )
}

export function ManualIntakeForm({
  value,
  source,
  busy,
  lockedByChat,
  rememberedCurrency,
  rememberedArrangement,
  onChange,
  onClear,
  onClearChat,
  onSubmit,
}: ManualIntakeProps) {
  const hasManualInput = hasManualDraftValues(value)
  const canSubmit = !busy && !lockedByChat && Boolean(value.role.trim() || value.location.trim())

  function updateField<K extends keyof ManualIntakeDraft>(key: K, fieldValue: ManualIntakeDraft[K]) {
    onChange({ ...value, [key]: fieldValue })
  }

  return (
    <section className="manual-intake-wrap" aria-label="Manual hiring intake">
      <div className="intake-divider" role="separator">
        <span>or enter details manually</span>
      </div>
      <form
        className="manual-intake"
        data-locked={lockedByChat}
        onSubmit={event => {
          event.preventDefault()
          if (canSubmit) onSubmit()
        }}
      >
        <div className="manual-header">
          <div className="manual-title">
            <ClipboardList size={16} aria-hidden="true" />
            <span>Manual intake</span>
            <span className="manual-mode-pill">
              {source === 'adzuna' ? 'Live Adzuna' : 'Sample'}
            </span>
          </div>
          {hasManualInput && !busy && !lockedByChat && (
            <button type="button" className="manual-clear-btn" onClick={onClear}>
              <RotateCcw size={13} aria-hidden="true" />
              Clear
            </button>
          )}
        </div>

        {lockedByChat && (
          <div className="intake-lock-bar" role="status">
            <span>
              <Lock size={13} aria-hidden="true" />
              Description box is filled — clear it to enter fields manually.
            </span>
            <button type="button" disabled={busy} onClick={onClearChat}>
              Clear description
            </button>
          </div>
        )}

        <fieldset className="manual-grid" disabled={busy || lockedByChat}>
          <label>
            Job role
            <input
              placeholder="e.g. Data Analyst, Civil Engineer"
              value={value.role}
              maxLength={200}
              onChange={event => updateField('role', event.target.value)}
            />
          </label>
          <label>
            City or region
            <input
              placeholder="e.g. Bangalore, Dallas"
              value={value.location}
              maxLength={200}
              onChange={event => updateField('location', event.target.value)}
            />
          </label>
          <label>
            Country (optional)
            <select
              value={value.country}
              onChange={event => updateField('country', event.target.value)}
            >
              <option value="">Auto-detect</option>
              {COUNTRIES.map(({ code, label }) => (
                <option key={code} value={code}>{label}</option>
              ))}
            </select>
          </label>
          <label>
            Seniority (optional)
            <input
              placeholder="e.g. Senior, Mid-level"
              value={value.seniority}
              maxLength={100}
              onChange={event => updateField('seniority', event.target.value)}
            />
          </label>
          <label>
            Work arrangement (optional)
            <select
              value={value.workArrangement}
              onChange={event => updateField('workArrangement', event.target.value)}
            >
              <option value="">
                {rememberedArrangement ? `Remembered (${rememberedArrangement})` : 'Any arrangement'}
              </option>
              <option value="remote">Remote</option>
              <option value="hybrid">Hybrid</option>
              <option value="onsite">On-site</option>
            </select>
          </label>
          <label>
            Preferred currency (optional)
            <select
              value={value.preferredCurrency}
              onChange={event => updateField('preferredCurrency', event.target.value)}
            >
              <option value="">
                {rememberedCurrency ? `Remembered (${rememberedCurrency})` : 'Market default'}
              </option>
              {CURRENCIES.map(code => (
                <option key={code} value={code}>{code}</option>
              ))}
            </select>
          </label>
        </fieldset>

        <div className="manual-footer">
          <p className="manual-hint">
            Clear details go straight to plan review; missing details prompt a quick question.
          </p>
          <button type="submit" className="manual-submit" disabled={!canSubmit}>
            Review &amp; build plan
            <ArrowRight size={15} aria-hidden="true" />
          </button>
        </div>
      </form>
    </section>
  )
}
