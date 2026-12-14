import type { BriefArtifact, MarketBrief, SearchAttempt } from '../reports/report-data'

export type WorkArrangement = 'remote' | 'hybrid' | 'onsite'

export type SearchPlan = {
  titles: string[]
  location: string
  country: string
  seniority?: string | null
  work_arrangement?: WorkArrangement | null
  preferred_currency?: string | null
  max_days: number
  target_postings: number
  rationale?: string | null
}

export type ApprovalPayload = {
  titles: string[]
  location: string
  country: string
  max_days: number
  seniority?: string | null
  work_arrangement?: WorkArrangement | null
  preferred_currency?: string | null
}

export type ConversationTurn = {
  sender: 'user' | 'assistant'
  text: string
  artifact_id?: string | null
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

type Question = { prompt: string; choices?: string[] }
export type ThreadSummary = {
  thread_id: string
  title: string
  status: 'needs_clarification' | 'needs_approval' | 'completed'
  source: 'sample' | 'adzuna'
  artifact_count: number
  updated_at: string
}
export type UserPreferences = {
  preferred_currency?: string | null
  work_arrangement?: WorkArrangement | null
  max_days?: number | null
}
export type Run =
  | {
    thread_id: string
    source: 'sample' | 'adzuna'
    history: ConversationTurn[]
    search_attempts: SearchAttempt[]
    notices: string[]
    status: 'needs_approval'
    questions: []
    search_plan: SearchPlan
    brief: null
    brief_markdown: null
    artifacts: BriefArtifact[]
    active_artifact_id: string | null
  }
  | {
    thread_id: string
    source: 'sample' | 'adzuna'
    history: ConversationTurn[]
    search_attempts: SearchAttempt[]
    notices: string[]
    status: 'needs_clarification'
    questions: Question[]
    brief: null
    brief_markdown: null
    artifacts: BriefArtifact[]
    active_artifact_id: string | null
  }
  | CompletedBriefRun

export type Turn = { from: 'user' | 'assistant'; text: string; artifact_id?: string | null }
