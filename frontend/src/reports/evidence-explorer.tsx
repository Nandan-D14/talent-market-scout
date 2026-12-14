import { ExternalLink, Search } from 'lucide-react'
import { useState } from 'react'
import { formatMoney, formatPostingSalary, type PostingEvidence } from './report-data'

export type Filter = Partial<Record<'employer' | 'skill' | 'age' | 'pay' | 'query', string>>
export const ageBands = ['Last 7 days', '8–30 days', 'Over 30 days', 'Undated']
const payBands = ['Disclosed', 'Predicted', 'Missing', 'Comparable', 'Included in benchmark', 'Excluded from benchmark']
const pageSize = 20
const normalize = (s: string) => s.trim().replace(/\s+/g, ' ').toLowerCase()

function matches(row: PostingEvidence, filter: Filter) {
  const { employer, skill, age, pay, query } = filter
  const days = row.age_days
  const band = ageBands[days == null ? 3 : days <= 7 ? 0 : days <= 30 ? 1 : 2]
  const salary = row.salary_calculation
  const disclosure = row.salary_min == null && row.salary_max == null ? 'Missing'
    : row.salary_is_predicted ? 'Predicted' : 'Disclosed'
  if (age && age !== band) return false
  if (pay && pay !== disclosure && !(salary && (
    (pay === 'Comparable' && salary.comparable) ||
    (pay === 'Included in benchmark' && salary.included) ||
    (pay === 'Excluded from benchmark' && !salary.included)
  ))) return false
  if (employer && normalize(row.employer ?? '') !== normalize(employer)) return false
  if (skill && !row.skills.includes(skill)) return false
  return !query || normalize([row.title, row.employer, row.source_id, row.matched_title, ...row.skills].join(' ')).includes(normalize(query))
}

function EvidenceRow({ row }: { row: PostingEvidence }) {
  const calc = row.salary_calculation
  return (
    <tr>
      <td data-label="Posting">
        {row.source_url && /^https?:\/\//i.test(row.source_url)
          ? <a href={row.source_url} target="_blank" rel="noreferrer">{row.title || row.source_id} <ExternalLink size={12} /></a>
          : <strong>{row.title || row.source_id}</strong>}
        <span>{row.employer || 'Unknown employer'} · {row.posted_at?.slice(0, 10) || 'Undated'}</span>
        {row.matched_title && <span>Matched to {row.matched_title}</span>}
      </td>
      <td data-label="Original pay">
        {formatPostingSalary(row) ?? 'No pay listed'}
        {row.original_currency && <span>Reported currency {row.original_currency}</span>}
        {row.salary_is_predicted && <span>Predicted</span>}
      </td>
      <td data-label="Annual calculation">
        {calc ? <>
          {calc.annual_amount != null && <strong>{formatMoney(calc.annual_amount, calc.currency)} {calc.currency}</strong>}
          {calc.period && <span>{calc.period} ({calc.period_source}) {calc.multiplier && ' × ' + calc.multiplier}</span>}
          <span>{calc.included ? 'Included in benchmark' : calc.exclusion_reason}</span>
        </> : 'Calculation unavailable'}
      </td>
      <td data-label="Skill evidence">
        {row.skill_evidence?.length ? (
          <details>
            <summary>{row.skills.join(', ')}</summary>
            {row.skill_evidence.map((claim, i) => (
              <p key={i}><strong>{claim.name}</strong> · {claim.priority}<br />“{claim.excerpt}”</p>
            ))}
          </details>
        ) : row.skills.join(', ') || 'None verified'}
      </td>
    </tr>
  )
}

export function EvidenceExplorer({ rows, initial, hasCalculations, hasAges }: {
  rows: PostingEvidence[]
  initial: Filter
  hasCalculations: boolean
  hasAges: boolean
}) {
  const [filter, setFilter] = useState(initial)
  const [page, setPage] = useState(0)
  const results = rows.filter(row => matches(row, filter))
  const employers = new Map<string, string>()
  for (const row of rows) {
    if (row.employer) employers.set(normalize(row.employer), row.employer.trim().replace(/\s+/g, ' '))
  }
  if (filter.employer) employers.set(normalize(filter.employer), filter.employer)
  const options: [keyof Filter, string, string[]][] = [
    ['employer', 'All employers', [...employers.values()].sort()],
    ['skill', 'All skills', [...new Set(rows.flatMap(r => r.skills))].sort()],
    ['age', 'All dates', hasAges ? ageBands : []],
    ['pay', 'All pay records', hasCalculations ? payBands : payBands.slice(0, 3)],
  ]
  function change(next: Filter) {
    setFilter(next)
    setPage(0)
  }
  const pages = Math.ceil(results.length / pageSize)
  return (
    <div className="evidence-explorer">
      <div className="evidence-filters">
        <label><Search size={15} /><input type="search" aria-label="Search postings" placeholder="Search postings"
          value={filter.query ?? ''} onChange={e => change({ ...filter, query: e.target.value })} /></label>
        {options.map(([key, name, values]) => (
          <select key={key} value={filter[key] ?? ''} aria-label={name} disabled={!values.length}
            onChange={e => change({ ...filter, [key]: e.target.value })}>
            <option value="">{name}</option>
            {values.map(value => <option key={value}>{value}</option>)}
          </select>
        ))}
        <button type="button" onClick={() => change({})}>Reset</button>
      </div>
      <div className="evidence-pages">
        <span role="status">{results.length} of {rows.length} postings</span>
        {pages > 1 && <>
          <button type="button" disabled={!page} onClick={() => setPage(page - 1)}>Previous</button>
          <span>{page + 1} / {pages}</span>
          <button type="button" disabled={page + 1 === pages} onClick={() => setPage(page + 1)}>Next</button>
        </>}
      </div>
      {results.length ? (
        <table aria-label="Supporting job postings">
          <thead><tr><th>Posting</th><th>Original pay</th><th>Annual calculation</th><th>Skill evidence</th></tr></thead>
          <tbody>
            {results.slice(page * pageSize, (page + 1) * pageSize).map(row => <EvidenceRow key={row.source_id} row={row} />)}
          </tbody>
        </table>
      ) : <p>{rows.length ? 'No matches. Try clearing a filter.' : 'There are no postings for this search.'}</p>}
    </div>
  )
}
