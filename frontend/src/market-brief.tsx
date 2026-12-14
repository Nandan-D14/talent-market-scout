import {
  Briefcase, Building2, CalendarClock, ChartNoAxesColumnIncreasing, ChevronDown,
  ClipboardList, Compass, Database, Download, ExternalLink, FileCode2, FileText,
  ListFilter, ShieldCheck, Sparkles, Wallet,
} from 'lucide-react'

export type SearchAttempt = {
  title_query: string
  lookback_days: number
  query_source: 'model' | 'planned'
  new_relevant_postings: number
  error: string | null
}

export type PostingEvidence = {
  source_id: string
  title: string
  employer: string | null
  posted_at: string | null
  source_url: string | null
  salary_min: number | null
  salary_max: number | null
  salary_currency: string | null
  salary_period: string | null
  salary_is_predicted: boolean
  skills: string[]
}

export type RecencyMetrics = {
  dated_postings: number
  undated_postings: number
  last_7_days: number
  last_30_days: number
  older_than_30_days: number
  earliest_date: string | null
  latest_date: string | null
  share_last_7_days: number | null
  share_last_30_days: number | null
}

export type EmployerCount = {
  name: string
  count: number
  share: number
}

export type DemandMetrics = {
  posting_count: number
  target_postings: number
  posting_shortfall: number
  source: 'sample' | 'adzuna'
  analysis_window_days: number
  recency: RecencyMetrics
  top_employers: EmployerCount[]
  known_employer_count: number
  unique_employer_count: number
}

export type CompensationMetrics = {
  analyzed_postings: number
  disclosed_count: number
  predicted_excluded_count: number
  disclosure_rate: number
  comparable_count: number
  excluded_incomparable_count: number
  currency: string | null
  pay_period: 'annual'
  median: number | null
  p25: number | null
  p75: number | null
  min_observed: number | null
  max_observed: number | null
  withheld_reason: string | null
  conversion_assumptions: string[]
}

export type SkillCount = {
  skill: string
  count: number
  share: number
}

export type Insight = {
  category: 'demand' | 'compensation' | 'skills'
  title: string
  finding: string
  confidence: 'High' | 'Medium' | 'Low'
  supporting_postings: number
  denominator_postings: number
  rationale: string
}

export type SalaryBandRecommendation = {
  available: boolean
  currency: string | null
  pay_period: 'annual' | null
  low: number | null
  median: number | null
  high: number | null
  supporting_postings: number
  reason: string
}

export type Recommendations = {
  recommended_title: string
  title_rationale: string
  skills_to_highlight: string[]
  skills_rationale: string
  salary_band: SalaryBandRecommendation
}

export type HiringOutlook = {
  label: 'Favourable' | 'Competitive' | 'Hard to fill'
  reason: string
}

export type ClarificationRecord = {
  field: string
  question: string
  answer: string
}

export type RunNotes = {
  clarifications: ClarificationRecord[]
  search_scope: string
  search_expansions: string[]
  postings_analyzed: number
  skill_extraction_method: 'llm' | 'keyword_fallback' | 'mixed' | 'keyword_sample' | 'none'
  data_gaps: string[]
  assumptions: string[]
}

export type MarketBrief = {
  role: string
  location: string
  source: 'sample' | 'adzuna'
  posting_count: number
  posting_shortfall: number
  skills: Record<string, number>
  summary: string
  summary_source: 'template' | 'llm'
  analysis_window_days: number
  demand: DemandMetrics
  compensation: CompensationMetrics
  top_skills: SkillCount[]
  insights: Insight[]
  recommendations: Recommendations
  hiring_outlook: HiringOutlook
  run_notes: RunNotes
  evidence_postings: PostingEvidence[]
}

export type CompletedBriefRun = {
  thread_id: string
  status: 'completed'
  notices: string[]
  questions: []
  search_attempts: SearchAttempt[]
  brief: MarketBrief
  brief_markdown: string
}

const EXTRACTION_LABELS: Record<RunNotes['skill_extraction_method'], string> = {
  llm: 'OpenRouter LLM (batched)',
  keyword_fallback: 'Keyword fallback',
  mixed: 'OpenRouter LLM + keyword fallback',
  keyword_sample: 'Keyword extraction (sample)',
  none: 'None',
}

function formatMoney(amount: number, currency: string | null): string {
  if (currency) {
    try {
      return new Intl.NumberFormat('en-US', {
        style: 'currency',
        currency,
        maximumFractionDigits: 0,
      }).format(amount)
    } catch {
      return `${currency} ${Math.round(amount).toLocaleString()}`
    }
  }
  return Math.round(amount).toLocaleString()
}

function formatPct(share: number): string {
  return `${(share * 100).toFixed(1)}%`
}

function slugifyFilename(brief: MarketBrief, extension: 'json' | 'md'): string {
  const slug = `${brief.role}-${brief.location}`
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 80)
  return `talent-market-brief-${slug || 'market-brief'}.${extension}`
}

function triggerDownload(content: string, filename: string, mimeType: string) {
  const blob = new Blob([content], { type: mimeType })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function formatPostingSalary(posting: PostingEvidence): string | null {
  if (posting.salary_is_predicted) return 'Predicted (excluded)'
  const { salary_min: min, salary_max: max, salary_currency: cur, salary_period: period } = posting
  if (min == null && max == null) return null
  const suffix = period ? `/${period}` : ''
  if (min != null && max != null && min !== max) {
    return `${formatMoney(min, cur)} – ${formatMoney(max, cur)}${suffix}`
  }
  const single = min ?? max
  return single != null ? `${formatMoney(single, cur)}${suffix}` : null
}

export function Brief({ run }: { run: CompletedBriefRun }) {
  const { brief, brief_markdown: markdown, search_attempts: attempts } = run
  const { demand, compensation, recommendations, hiring_outlook: outlook, run_notes: notes } = brief
  const evidencePreview = brief.evidence_postings.slice(0, 20)

  function downloadJson() {
    triggerDownload(
      JSON.stringify(brief, null, 2) + '\n',
      slugifyFilename(brief, 'json'),
      'application/json;charset=utf-8',
    )
  }

  function downloadMarkdown() {
    triggerDownload(
      markdown,
      slugifyFilename(brief, 'md'),
      'text/markdown;charset=utf-8',
    )
  }

  return (
    <section className="brief-content" aria-labelledby="brief-heading">
      <div className="brief-header">
        <div className="panel-heading">
          <span className="panel-icon"><FileText size={20} aria-hidden="true" /></span>
          <div>
            <h2 id="brief-heading" tabIndex={-1}>Market brief</h2>
            <p>{brief.role} · {brief.location} · Last {brief.analysis_window_days} days</p>
          </div>
        </div>
        <div className="brief-header-actions">
          <span className="source-tag">
            <Database size={14} aria-hidden="true" />
            {brief.source === 'adzuna' ? 'Adzuna' : 'Sample data'}
          </span>
          <div className="export-actions">
            <button type="button" onClick={downloadJson}>
              <FileCode2 size={14} aria-hidden="true" />JSON
            </button>
            <button type="button" onClick={downloadMarkdown}>
              <Download size={14} aria-hidden="true" />Markdown
            </button>
          </div>
        </div>
      </div>

      {attempts.some(attempt => attempt.error) && (
        <p role="alert">Partial results. {attempts.find(attempt => attempt.error)?.error}</p>
      )}

      <p className="brief-summary">{brief.summary}</p>

      <div className="outlook-card" data-outlook={outlook.label}>
        <div className="outlook-header">
          <Compass size={16} aria-hidden="true" />
          <span>Directional hiring outlook</span>
          <strong className="outlook-pill">{outlook.label}</strong>
        </div>
        <p>{outlook.reason}</p>
      </div>

      <div className="metrics-grid">
        <div className="metric-card">
          <span className="metric-label"><Briefcase size={14} aria-hidden="true" />Unique postings</span>
          <strong className="metric-value">{demand.posting_count.toLocaleString()}</strong>
          <span className="metric-sub">
            {demand.posting_shortfall > 0
              ? `${demand.posting_shortfall.toLocaleString()} short of ${demand.target_postings} target`
              : `Met ${demand.target_postings} posting target`}
          </span>
        </div>

        <div className="metric-card">
          <span className="metric-label"><CalendarClock size={14} aria-hidden="true" />Posting recency</span>
          {demand.recency.dated_postings > 0 ? (
            <>
              <strong className="metric-value">{demand.recency.last_7_days.toLocaleString()} <small>in 7d</small></strong>
              <span className="metric-sub">
                {demand.recency.last_30_days.toLocaleString()} in 30d · {demand.recency.dated_postings.toLocaleString()} dated
              </span>
            </>
          ) : (
            <>
              <strong className="metric-value">N/A</strong>
              <span className="metric-sub">Posting dates unavailable</span>
            </>
          )}
        </div>

        <div className="metric-card">
          <span className="metric-label"><Wallet size={14} aria-hidden="true" />Salary disclosure</span>
          <strong className="metric-value">{formatPct(compensation.disclosure_rate)}</strong>
          <span className="metric-sub">
            {compensation.disclosed_count.toLocaleString()} of {compensation.analyzed_postings.toLocaleString()} postings
            {compensation.predicted_excluded_count > 0
              ? ` (${compensation.predicted_excluded_count} predicted excl.)`
              : ''}
          </span>
        </div>

        <div className="metric-card">
          <span className="metric-label"><Wallet size={14} aria-hidden="true" />Annual median pay</span>
          {compensation.median != null && compensation.p25 != null && compensation.p75 != null ? (
            <>
              <strong className="metric-value">{formatMoney(compensation.median, compensation.currency)}</strong>
              <span className="metric-sub">
                Middle 50%: {formatMoney(compensation.p25, compensation.currency)} – {formatMoney(compensation.p75, compensation.currency)} (n={compensation.comparable_count})
              </span>
            </>
          ) : (
            <>
              <strong className="metric-value">Withheld</strong>
              <span className="metric-sub">{compensation.withheld_reason ?? 'Insufficient comparable salary data'}</span>
            </>
          )}
        </div>
      </div>

      <div className="brief-section">
        <h3><Sparkles size={17} aria-hidden="true" /> Recommendations</h3>
        <div className="recommendations-grid">
          <div className="rec-item">
            <span className="rec-label">Suggested job title</span>
            <strong>{recommendations.recommended_title}</strong>
            <p>{recommendations.title_rationale}</p>
          </div>
          <div className="rec-item">
            <span className="rec-label">Recommended salary band</span>
            {recommendations.salary_band.available
              && recommendations.salary_band.low != null
              && recommendations.salary_band.high != null ? (
              <strong>
                {formatMoney(recommendations.salary_band.low, recommendations.salary_band.currency)} –{' '}
                {formatMoney(recommendations.salary_band.high, recommendations.salary_band.currency)}
                <small> / yr</small>
              </strong>
            ) : (
              <strong>Unavailable</strong>
            )}
            <p>{recommendations.salary_band.reason}</p>
          </div>
          <div className="rec-item rec-skills">
            <span className="rec-label">Skills to highlight</span>
            {recommendations.skills_to_highlight.length > 0 ? (
              <div className="skill-chips">
                {recommendations.skills_to_highlight.map(skill => (
                  <span key={skill} className="skill-chip">{skill}</span>
                ))}
              </div>
            ) : (
              <strong>None identified</strong>
            )}
            <p>{recommendations.skills_rationale}</p>
          </div>
        </div>
      </div>

      {brief.insights.length > 0 && (
        <div className="brief-section">
          <h3><ShieldCheck size={17} aria-hidden="true" /> Evidence-backed insights</h3>
          <ul className="insights-list">
            {brief.insights.map((insight, index) => (
              <li key={`${insight.category}-${index}`} className="insight-card">
                <div className="insight-top">
                  <strong>{insight.title}</strong>
                  <div className="insight-meta">
                    <span className="confidence-badge" data-confidence={insight.confidence}>
                      {insight.confidence} confidence
                    </span>
                    <span className="support-count">
                      {insight.supporting_postings}/{insight.denominator_postings} postings
                    </span>
                  </div>
                </div>
                <p className="insight-finding">{insight.finding}</p>
                <p className="insight-rationale">{insight.rationale}</p>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="split-panels">
        <div className="brief-section">
          <h3><ChartNoAxesColumnIncreasing size={17} aria-hidden="true" /> Requested skills</h3>
          {brief.top_skills.length > 0 ? (
            <ul className="skills">
              {brief.top_skills.slice(0, 12).map(item => (
                <li key={item.skill}>
                  <span>{item.skill}</span>
                  <span>{item.count} ({formatPct(item.share)})</span>
                  <div className="skill-track" aria-hidden="true">
                    <div style={{ width: `${Math.min(100, item.share * 100)}%` }} />
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted-copy">No skill mentions were available.</p>
          )}
        </div>

        <div className="brief-section">
          <h3><Building2 size={17} aria-hidden="true" /> Top hiring employers</h3>
          {demand.top_employers.length > 0 ? (
            <ul className="skills">
              {demand.top_employers.map(employer => (
                <li key={employer.name}>
                  <span>{employer.name}</span>
                  <span>{employer.count} ({formatPct(employer.share)})</span>
                  <div className="skill-track" aria-hidden="true">
                    <div style={{ width: `${Math.min(100, employer.share * 100)}%` }} />
                  </div>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted-copy">Employer metadata was not available for these postings.</p>
          )}
        </div>
      </div>

      <details className="attempts">
        <summary>
          <ClipboardList size={16} aria-hidden="true" />Run notes &amp; assumptions
          <ChevronDown size={16} aria-hidden="true" />
        </summary>
        <div className="run-notes-body">
          <p><strong>Search scope:</strong> {notes.search_scope}</p>
          <p><strong>Skill extraction:</strong> {EXTRACTION_LABELS[notes.skill_extraction_method]}</p>
          {notes.clarifications.length > 0 && (
            <div>
              <strong>Clarifications</strong>
              <ul>
                {notes.clarifications.map((item, index) => (
                  <li key={index}><strong>{item.field}:</strong> {item.question} → {item.answer}</li>
                ))}
              </ul>
            </div>
          )}
          {notes.data_gaps.length > 0 && (
            <div>
              <strong>Data gaps &amp; caveats</strong>
              <ul>
                {notes.data_gaps.map((gap, index) => <li key={index}>{gap}</li>)}
              </ul>
            </div>
          )}
          {notes.assumptions.length > 0 && (
            <div>
              <strong>Methodology &amp; conversion assumptions</strong>
              <ul>
                {notes.assumptions.map((assumption, index) => <li key={index}>{assumption}</li>)}
              </ul>
            </div>
          )}
        </div>
      </details>

      {attempts.length > 0 && (
        <details className="attempts">
          <summary>
            <ListFilter size={16} aria-hidden="true" />Search attempts ({attempts.length})
            <ChevronDown size={16} aria-hidden="true" />
          </summary>
          <ol>
            {attempts.map((attempt, index) => (
              <li key={index}>
                {attempt.title_query} · {attempt.lookback_days} days · {attempt.new_relevant_postings} new postings ({attempt.query_source})
                {attempt.error && <p>{attempt.error}</p>}
              </li>
            ))}
          </ol>
        </details>
      )}

      {evidencePreview.length > 0 && (
        <details className="attempts">
          <summary>
            <FileText size={16} aria-hidden="true" />Posting evidence ({brief.evidence_postings.length})
            <ChevronDown size={16} aria-hidden="true" />
          </summary>
          <ul className="evidence-list">
            {evidencePreview.map(posting => {
              const salaryLabel = formatPostingSalary(posting)
              return (
                <li key={posting.source_id}>
                  <div className="evidence-row">
                    {posting.source_url ? (
                      <a href={posting.source_url} target="_blank" rel="noopener noreferrer">
                        {posting.title || posting.source_id}<ExternalLink size={12} aria-hidden="true" />
                      </a>
                    ) : (
                      <strong>{posting.title || posting.source_id}</strong>
                    )}
                    <span className="evidence-meta">
                      {[posting.employer, posting.posted_at, salaryLabel].filter(Boolean).join(' · ') || 'No metadata'}
                    </span>
                  </div>
                  {posting.skills.length > 0 && (
                    <div className="evidence-skills">{posting.skills.join(', ')}</div>
                  )}
                </li>
              )
            })}
          </ul>
          {brief.evidence_postings.length > evidencePreview.length && (
            <p className="muted-copy">
              Showing {evidencePreview.length} of {brief.evidence_postings.length} postings. Download JSON for the full evidence list.
            </p>
          )}
        </details>
      )}
    </section>
  )
}
