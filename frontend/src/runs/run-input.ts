import { makeId } from '../lib/storage/identity'
import type { ComposerDraft, ManualIntakeDraft } from '../lib/storage/drafts'
import type { RunRequest } from './api'
import type { Run } from './types'

export function chatRequest(
  text: string,
  draft: ComposerDraft,
  run: Run | null,
  activeArtifactId: string | undefined,
  failedRequest?: RunRequest,
): RunRequest {
  const { seniority, workArrangement, preferredCurrency } = draft
  let path = '/api/runs'
  let payload: Record<string, unknown>
  if (!run) {
    payload = {
      message: text,
      ...(seniority.trim() ? { seniority: seniority.trim() } : {}),
      ...(workArrangement ? { work_arrangement: workArrangement } : {}),
      ...(preferredCurrency ? { preferred_currency: preferredCurrency } : {}),
    }
  } else if (run.status === 'completed') {
    path = '/api/runs/' + encodeURIComponent(run.thread_id) + '/followup'
    payload = {
      message: text,
      request_id: failedRequest?.path === path
        && failedRequest.payload.message === text
        && failedRequest.payload.active_artifact_id === activeArtifactId
        ? failedRequest.payload.request_id : makeId(),
      ...(activeArtifactId ? { active_artifact_id: activeArtifactId } : {}),
    }
  } else {
    path = '/api/runs/' + encodeURIComponent(run.thread_id) + '/resume'
    payload = { message: text }
  }
  return { path, payload }
}

export function manualRequest(manualDraft: ManualIntakeDraft): { request: RunRequest; text: string } | null {
  const role = manualDraft.role.trim()
  const location = manualDraft.location.trim()
  if (!role && !location) return null

  const effectiveCurrency = manualDraft.preferredCurrency
  const effectiveArrangement = manualDraft.workArrangement
  const effectiveSeniority = manualDraft.seniority.trim()
  const payload: Record<string, unknown> = {
    ...(role ? { role } : {}),
    ...(location ? { location } : {}),
    ...(manualDraft.country ? { country: manualDraft.country } : {}),
    ...(effectiveSeniority ? { seniority: effectiveSeniority } : {}),
    ...(effectiveArrangement ? { work_arrangement: effectiveArrangement } : {}),
    ...(effectiveCurrency ? { preferred_currency: effectiveCurrency } : {}),
  }

  const baseText = role && location
    ? `${role} in ${location}`
    : (role || `Jobs in ${location}`)
  const extras = [
    manualDraft.country ? manualDraft.country.toUpperCase() : null,
    effectiveSeniority || null,
    effectiveArrangement || null,
    effectiveCurrency || null,
  ].filter(Boolean)
  const turnText = extras.length ? `${baseText} (${extras.join(', ')})` : baseText
  return { request: { path: '/api/runs', payload }, text: turnText }
}
