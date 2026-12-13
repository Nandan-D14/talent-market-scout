import { Check, ListFilter, Plus, X } from 'lucide-react'
import { useState } from 'react'
import { AILoader } from './smooth-ui'

const regions = new Intl.DisplayNames(['en'], { type: 'region' })
const countries = 'at au be br ca ch de es fr gb in it mx nl nz pl sg us za'
  .split(' ')
  .map((code) => ({ code, label: regions.of(code.toUpperCase()) ?? code.toUpperCase() }))
  .sort((a, b) => a.label.localeCompare(b.label))

export type SearchPlan = {
  titles: string[]
  location: string
  country: string
  max_days: number
  target_postings: number
}

type PlanProps = {
  plan: SearchPlan
  busy: boolean
  error?: string
  onApprove: (approval: Omit<SearchPlan, 'target_postings'>) => void
}

export function PlanEditor({ plan, busy, error, onApprove }: PlanProps) {
  const [titles, setTitles] = useState(plan.titles)
  const [location, setLocation] = useState(plan.location)
  const [country, setCountry] = useState(plan.country)
  const [maxDays, setMaxDays] = useState(plan.max_days)
  const normalized = titles.map(title => title.trim().toLowerCase())
  const duplicate = new Set(normalized).size !== titles.length
  const valid = location.trim() && normalized.every(Boolean) && !duplicate

  return (
    <form className="brief-content plan" aria-label="Review search plan" onSubmit={event => {
      event.preventDefault()
      if (valid && !busy) {
        onApprove({ titles: titles.map(title => title.trim()), location: location.trim(), country, max_days: maxDays })
      }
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
            {titles.length < 3 && (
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
          <input required value={location} maxLength={200} onChange={event => setLocation(event.target.value)} />
        </label>
        <label>Country
          <select value={country} onChange={event => setCountry(event.target.value)}>
            {countries.map(({ code, label }) => <option key={code} value={code}>{label}</option>)}
          </select>
        </label>
        <label className="plan-window">Search window
          <select value={maxDays} onChange={event => setMaxDays(Number(event.target.value))}>
            <option value={30}>Last 30 days only</option>
            <option value={60}>30 days, then 60 if needed</option>
            <option value={90}>30 days, then 60 and 90 if needed</option>
          </select>
        </label>
      </fieldset>
      {error && <p role="alert">{error}</p>}
      {busy ? <AILoader label="Searching Adzuna for matching jobs" /> : (
        <button type="submit" className="approve" disabled={!valid}><Check size={17} />Approve and search</button>
      )}
    </form>
  )
}
