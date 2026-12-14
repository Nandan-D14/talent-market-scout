import { useEffect, useState } from 'react'
import {
  clearComposerDraft,
  clearManualDraft,
  EMPTY_MANUAL_DRAFT,
  loadComposerDraft,
  loadManualDraft,
  saveComposerDraft,
  saveManualDraft,
  type ComposerDraft,
} from '../lib/storage/drafts'
import type { UserPreferences } from './types'

const EMPTY_COMPOSER: ComposerDraft = {
  draft: '',
  showOptions: false,
  seniority: '',
  workArrangement: '',
  preferredCurrency: '',
}

export function useRunDrafts() {
  const [composer, setComposer] = useState(() => loadComposerDraft() ?? EMPTY_COMPOSER)
  const [manualDraft, setManualDraft] = useState(loadManualDraft)

  useEffect(() => { saveComposerDraft(composer) }, [composer])
  useEffect(() => { saveManualDraft(manualDraft) }, [manualDraft])

  function updateComposer(changes: Partial<ComposerDraft>) {
    setComposer(previous => ({ ...previous, ...changes }))
  }

  function clearManual() {
    setManualDraft({ ...EMPTY_MANUAL_DRAFT })
    clearManualDraft()
  }

  function clearAfterSubmission() {
    setComposer(previous => previous.draft ? { ...previous, draft: '' } : previous)
    clearComposerDraft()
    clearManual()
  }

  function resetDrafts(preferences: UserPreferences) {
    setComposer(previous => ({
      ...EMPTY_COMPOSER,
      showOptions: previous.showOptions,
      workArrangement: preferences.work_arrangement ?? '',
      preferredCurrency: preferences.preferred_currency ?? '',
    }))
    clearComposerDraft()
    clearManual()
  }

  function prefillPreferences(preferences: UserPreferences) {
    setComposer(previous => {
      const workArrangement = previous.workArrangement || preferences.work_arrangement || ''
      const preferredCurrency = previous.preferredCurrency || preferences.preferred_currency || ''
      if (workArrangement === previous.workArrangement && preferredCurrency === previous.preferredCurrency) return previous
      return { ...previous, workArrangement, preferredCurrency }
    })
  }

  return { composer, manualDraft, setManualDraft, updateComposer, clearManual, clearAfterSubmission, resetDrafts, prefillPreferences }
}
