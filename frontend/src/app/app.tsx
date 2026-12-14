import { ApiKeyModal } from '../components/api-key-modal'
import { RunComposer } from '../components/chat/run-composer'
import { RunConversation } from '../components/chat/run-conversation'
import { ArtifactPanel } from '../reports/artifact-panel'
import { useRunSession } from '../runs/use-run-session'
import { AppHeader } from './app-header'
import { useApiKey } from './use-api-key'

export function App() {
  const session = useRunSession()
  const apiKey = useApiKey()
  const { run, started, busy, restoring, artifacts, activeArtifact, panelOpen, approval } = session
  const hasArtifacts = artifacts.length > 0
  const showArtifactPane = hasArtifacts && panelOpen

  return (
    <>
      <AppHeader
        connection={apiKey.connection}
        hasCustomApiKey={Boolean(apiKey.llmConfig?.apiKey)}
        serverConfigured={apiKey.serverLlmInfo.configured}
        recentThreads={session.recentThreads}
        activeThreadId={run?.thread_id}
        hasArtifacts={hasArtifacts}
        panelOpen={panelOpen}
        artifactVersion={activeArtifact?.version}
        started={started}
        busy={busy}
        threadSwitchDisabled={session.threadSwitchDisabled}
        onOpenApiKey={apiKey.openApiKeyModal}
        onOpenThread={session.openSavedThread}
        onOpenArtifactPanel={() => session.setPanelOpen(true)}
        onReset={session.reset}
      />
      <div className={showArtifactPane ? 'workspace has-artifact' : 'workspace'}>
        <main className={started || restoring ? 'chat-pane active' : 'chat-pane welcome'}>
          <RunConversation
            run={run}
            history={session.history}
            started={started}
            restoring={restoring}
            busy={busy}
            mutationStatus={session.mutationStatus}
            mutationError={session.mutationError}
            streamError={approval.error}
            streamEvents={approval.events}
            streamSamples={approval.samples}
            artifacts={artifacts}
            activeArtifact={activeArtifact}
            panelOpen={panelOpen}
            openArtifact={session.openArtifact}
            approveWithStream={session.approveWithStream}
            onOpenApiKey={apiKey.openApiKeyModal}
          />
          {run?.source === 'sample' ? (
            <p role="status">Start a new chat to search live Adzuna postings.</p>
          ) : !restoring && run?.status !== 'needs_approval' && (
            <RunComposer
              run={run}
              busy={busy}
              started={started}
              apiKeyModalOpen={apiKey.showApiKeyModal}
              restoreNotice={session.restoreNotice}
              mutationError={session.mutationError}
              canRetry={session.canRetry}
              hasChatDraft={session.hasChatDraft}
              hasManualInput={session.hasManualInput}
              drafts={session.drafts}
              savedPrefs={session.savedPrefs}
              activeArtifact={activeArtifact}
              artifactCount={artifacts.length}
              send={session.send}
              submitManual={session.submitManual}
              retryLastMutation={session.retryLastMutation}
              clearSavedPreferences={session.clearSavedPreferences}
              onOpenApiKey={apiKey.openApiKeyModal}
            />
          )}
        </main>
        {showArtifactPane && (
          <ArtifactPanel
            artifacts={artifacts}
            activeArtifactId={activeArtifact?.id ?? null}
            onSelect={session.setActiveArtifactId}
            onClose={() => session.setPanelOpen(false)}
          />
        )}
      </div>
      <ApiKeyModal
        open={apiKey.showApiKeyModal}
        initialConfig={apiKey.llmConfig}
        serverConfigured={apiKey.serverLlmInfo.configured}
        serverDefaultModel={apiKey.serverLlmInfo.defaultModel}
        serverDefaultBaseUrl={apiKey.serverLlmInfo.defaultBaseUrl}
        onSave={apiKey.handleSaveApiKey}
        onClear={apiKey.handleClearApiKey}
        onClose={apiKey.handleCloseApiKeyModal}
      />
    </>
  )
}
