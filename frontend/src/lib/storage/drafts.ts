import { readJson, removeKey, writeJson } from './local'

const COMPOSER_DRAFT_KEY = 'tms_composer_draft'
const MANUAL_DRAFT_KEY = 'tms_manual_draft'
const PLAN_DRAFT_PREFIX = 'tms_plan_draft:'

export type ComposerDraft = {
  draft: string
  showOptions: boolean
  seniority: string
  workArrangement: string
  preferredCurrency: string
}

export type ManualIntakeDraft = {
  role: string
  location: string
  country: string
  seniority: string
  workArrangement: string
  preferredCurrency: string
}

export const EMPTY_MANUAL_DRAFT: ManualIntakeDraft = {
  role: '',
  location: '',
  country: '',
  seniority: '',
  workArrangement: '',
  preferredCurrency: '',
}

export type PlanDraft = {
  titles: string[]
  location: string
  country: string
  maxDays: number
  seniority: string
  workArrangement: string
  preferredCurrency: string
}

export function loadComposerDraft(): ComposerDraft | null {
  const data = readJson<Partial<ComposerDraft>>(COMPOSER_DRAFT_KEY)
  if (!data || typeof data !== 'object') return null
  return {
    draft: typeof data.draft === 'string' ? data.draft : '',
    showOptions: Boolean(data.showOptions),
    seniority: typeof data.seniority === 'string' ? data.seniority : '',
    workArrangement: typeof data.workArrangement === 'string' ? data.workArrangement : '',
    preferredCurrency: typeof data.preferredCurrency === 'string' ? data.preferredCurrency : '',
  }
}

export function saveComposerDraft(draft: ComposerDraft): void {
  writeJson(COMPOSER_DRAFT_KEY, draft)
}

export function clearComposerDraft(): void {
  removeKey(COMPOSER_DRAFT_KEY)
}

export function loadManualDraft(): ManualIntakeDraft {
  const data = readJson<Partial<ManualIntakeDraft>>(MANUAL_DRAFT_KEY)
  if (!data || typeof data !== 'object') return { ...EMPTY_MANUAL_DRAFT }
  return {
    role: typeof data.role === 'string' ? data.role : '',
    location: typeof data.location === 'string' ? data.location : '',
    country: typeof data.country === 'string' ? data.country : '',
    seniority: typeof data.seniority === 'string' ? data.seniority : '',
    workArrangement: typeof data.workArrangement === 'string' ? data.workArrangement : '',
    preferredCurrency: typeof data.preferredCurrency === 'string' ? data.preferredCurrency : '',
  }
}

export function saveManualDraft(draft: ManualIntakeDraft): void {
  writeJson(MANUAL_DRAFT_KEY, draft)
}

export function clearManualDraft(): void {
  removeKey(MANUAL_DRAFT_KEY)
}

export function loadPlanDraft(threadId: string): PlanDraft | null {
  const data = readJson<Partial<PlanDraft>>(PLAN_DRAFT_PREFIX + threadId)
  if (!data || typeof data !== 'object' || !Array.isArray(data.titles) || !data.titles.length) {
    return null
  }
  return {
    titles: data.titles.map(item => (typeof item === 'string' ? item : '')),
    location: typeof data.location === 'string' ? data.location : '',
    country: typeof data.country === 'string' ? data.country : 'us',
    maxDays: typeof data.maxDays === 'number' ? data.maxDays : 90,
    seniority: typeof data.seniority === 'string' ? data.seniority : '',
    workArrangement: typeof data.workArrangement === 'string' ? data.workArrangement : '',
    preferredCurrency: typeof data.preferredCurrency === 'string' ? data.preferredCurrency : '',
  }
}

export function savePlanDraft(threadId: string, draft: PlanDraft): void {
  writeJson(PLAN_DRAFT_PREFIX + threadId, draft)
}

export function clearPlanDraft(threadId: string): void {
  removeKey(PLAN_DRAFT_PREFIX + threadId)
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
