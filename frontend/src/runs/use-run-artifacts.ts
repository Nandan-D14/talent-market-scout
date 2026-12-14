import { useEffect, useRef, useState } from 'react'
import { loadArtifactUi, saveArtifactUi, type ArtifactUiState } from '../lib/storage/artifact-ui'
import type { Run } from './types'

export function useRunArtifacts(run: Run | null, initialArtifactUi: ArtifactUiState | null) {
  const initialArtifacts = run?.artifacts ?? []
  const [activeArtifactId, setActiveArtifactId] = useState<string | null>(
    initialArtifactUi?.activeArtifactId
      ?? run?.active_artifact_id
      ?? initialArtifacts[initialArtifacts.length - 1]?.id
      ?? null,
  )
  const [panelOpen, setPanelOpen] = useState(initialArtifactUi?.panelOpen ?? initialArtifacts.length > 0)
  const knownArtifactCount = useRef(initialArtifacts.length)
  const artifacts = run?.artifacts ?? []
  const activeArtifact = artifacts.find(item => item.id === activeArtifactId) ?? artifacts[artifacts.length - 1] ?? null

  useEffect(() => {
    if (run?.thread_id) {
      saveArtifactUi(run.thread_id, { activeArtifactId, panelOpen })
    }
  }, [run?.thread_id, activeArtifactId, panelOpen])

  function restore(restored: Run, forceOpenArtifact: boolean) {
    const restoredArtifacts = restored.artifacts ?? []
    knownArtifactCount.current = restoredArtifacts.length
    const savedUi = loadArtifactUi(restored.thread_id)
    const resolvedArtifactId = (
      savedUi?.activeArtifactId && restoredArtifacts.some(item => item.id === savedUi.activeArtifactId)
        ? savedUi.activeArtifactId
        : restored.active_artifact_id ?? restoredArtifacts[restoredArtifacts.length - 1]?.id ?? null
    )
    setActiveArtifactId(resolvedArtifactId)
    setPanelOpen(
      restoredArtifacts.length > 0
        ? (forceOpenArtifact || (savedUi?.panelOpen ?? true))
        : false,
    )
  }

  function update(response: Run) {
    const artifactList = response.artifacts ?? []
    if (artifactList.length > knownArtifactCount.current) {
      knownArtifactCount.current = artifactList.length
      const newestId = response.active_artifact_id ?? artifactList[artifactList.length - 1]?.id ?? null
      setActiveArtifactId(newestId)
      setPanelOpen(true)
      saveArtifactUi(response.thread_id, { activeArtifactId: newestId, panelOpen: true })
    } else if (response.active_artifact_id && !activeArtifactId) {
      setActiveArtifactId(response.active_artifact_id)
    }
  }

  function openArtifact(artifactId: string) {
    setActiveArtifactId(artifactId)
    setPanelOpen(true)
  }

  function reset() {
    setActiveArtifactId(null)
    setPanelOpen(false)
    knownArtifactCount.current = 0
  }

  return { artifacts, activeArtifact, panelOpen, setPanelOpen, setActiveArtifactId, openArtifact, restore, update, reset }
}
