import { useMutation } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import { clearPlanDraft, hasManualDraftValues } from '../lib/storage/drafts'
import { deletePreferences, fetchPreferences, submitRun, type RunRequest } from './api'
import { chatRequest, manualRequest } from './run-input'
import type { ApprovalPayload, ConversationTurn, Run, Turn, UserPreferences } from './types'
import { useApprovalStream } from './use-approval-stream'
import { useRunArtifacts } from './use-run-artifacts'
import { useRunDrafts } from './use-run-drafts'
import { readInitialSession, rememberRun, useSavedThreads } from './use-saved-threads'

function toTurns(history: ConversationTurn[] | undefined): Turn[] {
  if (!history?.length) return []
  return history.map(turn => ({
    from: turn.sender,
    text: turn.text,
    artifact_id: turn.artifact_id ?? null,
  }))
}

export function useRunSession() {
  const [initial] = useState(readInitialSession)
  const [run, setRun] = useState<Run | null>(initial.cachedRun)
  const [history, setHistory] = useState<Turn[]>(() => toTurns(initial.cachedRun?.history))
  const [savedPrefs, setSavedPrefs] = useState<UserPreferences>({})
  const drafts = useRunDrafts()
  const { composer, manualDraft } = drafts
  const approval = useApprovalStream()

  async function refreshPreferences(applyToDraft: boolean, signal?: AbortSignal) {
    try {
      const prefs = await fetchPreferences(signal)
      if (!prefs || signal?.aborted) return
      setSavedPrefs(prefs)
      if (applyToDraft) drafts.prefillPreferences(prefs)
    } catch {
      // Preference memory is optional.
    }
  }

  const report = useRunArtifacts(run, initial.artifactUi)
  const savedThreads = useSavedThreads({
    restoringOnMount: Boolean(initial.threadId && !initial.cachedRun),
    initializePreferences: signal => refreshPreferences(true, signal),
    onRestore: hydrateRun,
    onMissingRun() {
      setRun(null)
      setHistory([])
    },
  })

  function hydrateRun(restored: Run, forceOpenArtifact: boolean) {
    setRun(restored)
    rememberRun(restored)
    const restoredTurns = toTurns(restored.history)
    setHistory(restoredTurns.length ? restoredTurns : [{ from: 'assistant', text: 'Restored saved run.' }])
    report.restore(restored, forceOpenArtifact)
  }

  function applyRunSuccess(response: Run) {
    setRun(response)
    drafts.clearAfterSubmission()
    if (response.status !== 'needs_approval') {
      clearPlanDraft(response.thread_id)
    }
    savedThreads.clearNotice()
    rememberRun(response)
    const serverTurns = toTurns(response.history)
    if (serverTurns.length) {
      setHistory(serverTurns)
    } else {
      const prompts = response.questions.map(question => question.prompt)
      if (prompts.length) {
        setHistory(previous => [...previous, { from: 'assistant', text: prompts.join(' ') }])
      }
    }
    report.update(response)
    void savedThreads.refreshRecentThreads()
    if (response.status === 'completed') {
      void refreshPreferences(false)
    }
  }

  const submitting = useRef(false)
  const mutation = useMutation({
    mutationFn: submitRun,
    onSettled() { submitting.current = false },
    retry: false,
    onSuccess: applyRunSuccess,
  })
  const busy = mutation.isPending || approval.streaming
  const started = history.length > 0 || Boolean(run)
  const hasChatDraft = !run && composer.draft.trim().length > 0
  const hasManualInput = !run && hasManualDraftValues(manualDraft)
  async function approveWithStream(threadId: string, payload: ApprovalPayload) {
    if (busy || submitting.current) return
    submitting.current = true
    mutation.reset()
    try {
      const response = await approval.approve(threadId, payload)
      if (response) applyRunSuccess(response)
    } finally {
      submitting.current = false
    }
  }

  function send(overrideText?: string) {
    const text = (overrideText ?? composer.draft).trim()
    if (!text || run?.source === 'sample' || busy || submitting.current || (!run && hasManualInput)) return

    const request = chatRequest(
      text, composer, run, report.activeArtifact?.id, mutation.isError ? mutation.variables : undefined,
    )
    submitTurn(text, request)
  }

  function submitManual() {
    if (run || busy || submitting.current || hasChatDraft) return
    const submission = manualRequest(manualDraft)
    if (submission) submitTurn(submission.text, submission.request)
  }

  function submitTurn(text: string, request: RunRequest) {
    submitting.current = true
    approval.clearError()
    setHistory(previous => {
      const turns = mutation.isError ? previous.slice(0, -1) : previous
      return [...turns, { from: 'user', text }]
    })
    mutation.mutate(request)
  }

  function retryLastMutation() {
    if (busy || submitting.current || !mutation.variables) return
    submitting.current = true
    approval.clearError()
    mutation.mutate(mutation.variables)
  }

  async function openSavedThread(threadId: string) {
    if (mutation.isPending || (submitting.current && !approval.streaming) || threadId === run?.thread_id) return
    approval.reset()
    mutation.reset()
    await savedThreads.open(threadId)
  }

  function reset() {
    savedThreads.reset()
    approval.reset()
    mutation.reset()
    if (run?.thread_id) {
      clearPlanDraft(run.thread_id)
    }
    setRun(null)
    setHistory([])
    drafts.resetDrafts(savedPrefs)
    report.reset()
    void refreshPreferences(true)
  }

  async function clearSavedPreferences() {
    try {
      await deletePreferences()
    } catch {
      // Clear local values even when the server is unreachable.
    }
    setSavedPrefs({})
    drafts.updateComposer({ workArrangement: '', preferredCurrency: '' })
  }

  return {
    run,
    history,
    started,
    busy,
    restoring: savedThreads.restoring,
    restoreNotice: savedThreads.restoreNotice,
    recentThreads: savedThreads.recentThreads,
    threadSwitchDisabled: mutation.isPending,
    openSavedThread,
    reset,
    artifacts: report.artifacts,
    activeArtifact: report.activeArtifact,
    panelOpen: report.panelOpen,
    openArtifact: report.openArtifact,
    setPanelOpen: report.setPanelOpen,
    setActiveArtifactId: report.setActiveArtifactId,
    drafts,
    hasChatDraft,
    hasManualInput,
    savedPrefs,
    clearSavedPreferences,
    send,
    submitManual,
    mutationStatus: mutation.status,
    mutationError: mutation.error?.message,
    canRetry: Boolean(mutation.variables),
    retryLastMutation,
    approveWithStream,
    approval,
  }
}
