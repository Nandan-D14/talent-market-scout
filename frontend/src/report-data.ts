export type SearchAttempt = {
  title_query: string
  lookback_days: number
  query_source: 'model' | 'planned'
  new_relevant_postings: number
  api_total_count?: number | null
  error: string | null
}

export type SalaryCalculation = {
  currency: string | null
  period: string | null
  period_source: 'explicit' | 'inferred' | 'assumed' | null
  multiplier: number | null
  annual_amount: number | null
  comparable: boolean
  included: boolean
  exclusion_reason: string | null
}

export type PostingEvidence = {
  age_days?: number | null
  salary_calculation?: SalaryCalculation | null
  original_period?: string | null
  original_currency?: string | null
  matched_title?: string | null
  skill_evidence?: { name: string; priority: 'required' | 'preferred' | 'unspecified'; excerpt: string }[]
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
  api_reported_count?: number | null
  work_arrangement_matches?: number | null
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

type PlanSnapshot = {
  titles: string[]
  location: string
  country?: string | null
  max_days: number
  seniority?: string | null
  work_arrangement?: string | null
  preferred_currency?: string | null
}

export type RunNotes = {
  proposed_plan?: PlanSnapshot | null
  approved_plan?: PlanSnapshot | null
  approval_changes?: string[]
  automatic_expansions?: string[]
  clarifications: ClarificationRecord[]
  search_scope: string
  search_expansions: string[]
  postings_analyzed: number
  skill_extraction_method: 'llm' | 'keyword_fallback' | 'mixed' | 'keyword_sample' | 'none'
  data_gaps: string[]
  assumptions: string[]
}

export type MarketBrief = {
  generated_at?: string | null
  country?: string | null
  role: string
  location: string
  seniority?: string | null
  work_arrangement?: 'remote' | 'hybrid' | 'onsite' | null
  preferred_currency?: string | null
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

export type ConversationTurn = {
  sender: 'user' | 'assistant'
  text: string
  artifact_id?: string | null
}

export type BriefArtifact = {
  id: string
  version: number
  title: string
  created_at: string
  search_attempts: SearchAttempt[]
  brief: MarketBrief
  brief_markdown: string
}

export type CompletedBriefRun = {
  thread_id: string
  status: 'completed'
  source: 'sample' | 'adzuna'
  history: ConversationTurn[]
  notices: string[]
  questions: []
  search_attempts: SearchAttempt[]
  brief: MarketBrief
  brief_markdown: string
  artifacts: BriefArtifact[]
  active_artifact_id: string | null
}

export const EXTRACTION_LABELS: Record<RunNotes['skill_extraction_method'], string> = {
  llm: 'LLM (batched)',
  keyword_fallback: 'Keyword fallback',
  mixed: 'LLM + keyword fallback',
  keyword_sample: 'Keyword extraction (sample)',
  none: 'None',
}

export function formatMoney(amount: number, currency: string | null): string {
  if (currency) {
    try {
      return new Intl.NumberFormat('en-US', {
        style: 'currency',
        currency,
        minimumFractionDigits: 0,
        maximumFractionDigits: 2,
      }).format(amount)
    } catch {
      return `${currency} ${Math.round(amount).toLocaleString()}`
    }
  }
  return Math.round(amount).toLocaleString()
}

export function formatPct(share: number): string {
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

export function formatPostingSalary(posting: PostingEvidence): string | null {
  const { salary_min: min, salary_max: max, salary_currency: cur, salary_period: period } = posting
  if (min == null && max == null) return null
  const suffix = (posting.original_period || period) ? `/${posting.original_period || period}` : ''
  if (min != null && max != null && min !== max) {
    return `${formatMoney(min, cur)} – ${formatMoney(max, cur)}${suffix}`
  }
  const single = min ?? max
  return single != null ? `${formatMoney(single, cur)}${suffix}` : null
}

export function downloadReport(artifact: BriefArtifact, extension: 'json' | 'md') {
  const json = extension === 'json'
  triggerDownload(
    json ? JSON.stringify(artifact.brief, null, 2) + '\n' : artifact.brief_markdown,
    slugifyFilename(artifact.brief, extension),
    (json ? 'application/json' : 'text/markdown') + ';charset=utf-8',
  )
}
