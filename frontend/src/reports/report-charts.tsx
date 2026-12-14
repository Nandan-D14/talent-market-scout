import { formatMoney, formatPct, type CompensationMetrics, type Insight } from './report-data'
import type { Filter } from './evidence-explorer'

type Drill = (filter: Filter) => void
type Bar = { name: string; count: number; filter: Filter }

export function Bars({ title, rows, total, inspect, disabled, ranked }: {
  title: string; rows: Bar[]; total: number; inspect: Drill; disabled?: boolean; ranked?: boolean
}) {
  const scale = Math.max(1, ...rows.map(row => row.count))
  return (
    <figure className="report-bars">
      <figcaption>{title}<span>Postings · Share</span></figcaption>
      {rows.some(row => row.count > 0) ? rows.map(({ name, count, filter }, i) => (
        <button key={name} type="button" disabled={!count || disabled} title={disabled ? 'Details unavailable' : 'View matching postings'}
          onClick={() => inspect(filter)}>
          <span>{ranked && <small>{String(i + 1).padStart(2, '0')}</small>}{name}</span>
          <span className="bar-track" aria-hidden="true"><i style={{width: count / scale * 100 + '%'}} /></span>
          <span><b>{count}</b> {formatPct(count / total)}</span>
        </button>
      )) : <p>No data available for this sample.</p>}
    </figure>
  )
}

export function PayRange({ pay, inspect, legacy }: { pay: CompensationMetrics; inspect: Drill; legacy: boolean }) {
  const { p25, p75, median, currency } = pay
  if (median == null || p25 == null || p75 == null) {
    return <p className="report-caveat">{pay.withheld_reason || 'Insufficient comparable salaries.'}</p>
  }
  const position = p25 === p75 ? 50 : 100 * (median - p25) / (p75 - p25)
  return (
    <figure className="report-range">
      <figcaption>Middle 50% of annual pay <span>{pay.comparable_count} comparable · {currency}</span></figcaption>
      <button type="button" disabled={legacy} onClick={() => inspect({ pay: 'Included in benchmark' })}
        title={legacy ? 'Calculation details unavailable' : 'Inspect contributing salaries'}>
        <span className="range-values">
          {([['P25', p25], ['Median', median], ['P75', p75]] as const).map(([label, amount]) => (
            <span key={label}><small>{label}</small>{formatMoney(amount, currency)}</span>
          ))}
        </span>
        <span className="range-line" aria-hidden="true"><i style={{left: position + '%'}} /></span>
      </button>
    </figure>
  )
}

export function Disclosure({ pay, inspect }: { pay: CompensationMetrics; inspect: Drill }) {
  const total = pay.analyzed_postings
  const segments = [
    {name: 'Disclosed', count: pay.disclosed_count},
    {name: 'Predicted', count: pay.predicted_excluded_count},
    {name: 'Missing', count: total - pay.disclosed_count - pay.predicted_excluded_count},
  ]
  return (
    <figure className="report-disclosure">
      <figcaption>Salary disclosure <span>{total} postings</span></figcaption>
      {total ? <>
        <div className="disclosure-track">
          {segments.map(({ name, count }) => count > 0 && (
            <button type="button" key={name} style={{width: count / total * 100 + '%'}}
              aria-label={name + ' pay, ' + count + ' postings'} title={name + ' · ' + count}
              data-kind={name} onClick={() => inspect({ pay: name })} />
          ))}
        </div>
        {segments.map(({ name, count }) => (
          <button key={name} type="button" className="disclosure-key" disabled={!count} onClick={() => inspect({ pay: name })}>
            <i data-kind={name} aria-hidden="true"/>{name}<b>{count}</b>{formatPct(count / total)}
          </button>
        ))}
      </> : <p>No pay data available.</p>}
    </figure>
  )
}

export function Finding({ insight }: { insight?: Insight }) {
  if (!insight) return null
  return (
    <div className="report-finding">
      <p>{insight.finding}</p>
      <details>
        <summary>
          <span data-level={insight.confidence}>{insight.confidence} confidence</span>
          <span>{insight.supporting_postings}/{insight.denominator_postings} postings</span>
        </summary>
        <p>{insight.rationale}</p>
      </details>
      <p className="print-explanation">{insight.rationale}</p>
    </div>
  )
}
