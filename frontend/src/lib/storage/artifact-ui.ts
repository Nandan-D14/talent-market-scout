import { readJson, writeJson } from './local'

const ARTIFACT_UI_PREFIX = 'tms_artifact_ui:'

export type ArtifactUiState = {
  activeArtifactId: string | null
  panelOpen: boolean
}

export function loadArtifactUi(threadId: string): ArtifactUiState | null {
  const data = readJson<Partial<ArtifactUiState>>(ARTIFACT_UI_PREFIX + threadId)
  if (!data || typeof data !== 'object') return null
  return {
    activeArtifactId: typeof data.activeArtifactId === 'string' ? data.activeArtifactId : null,
    panelOpen: Boolean(data.panelOpen),
  }
}

export function saveArtifactUi(threadId: string, state: ArtifactUiState): void {
  writeJson(ARTIFACT_UI_PREFIX + threadId, state)
}
