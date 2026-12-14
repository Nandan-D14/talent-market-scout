import { History, KeyRound, PanelRightOpen, Plus, Radar } from 'lucide-react'
import { useState } from 'react'
import type { ThreadSummary } from '../runs/types'

type AppHeaderProps = {
  connection: string
  hasCustomApiKey: boolean
  serverConfigured: boolean | null
  recentThreads: ThreadSummary[]
  activeThreadId: string | undefined
  hasArtifacts: boolean
  panelOpen: boolean
  artifactVersion: number | undefined
  started: boolean
  busy: boolean
  threadSwitchDisabled: boolean
  onOpenApiKey: () => void
  onOpenThread: (threadId: string) => void
  onOpenArtifactPanel: () => void
  onReset: () => void
}

export function AppHeader({
  connection, hasCustomApiKey, serverConfigured, recentThreads, activeThreadId,
  hasArtifacts, panelOpen, artifactVersion, started, busy, threadSwitchDisabled,
  onOpenApiKey, onOpenThread, onOpenArtifactPanel, onReset,
}: AppHeaderProps) {
  const [showHistory, setShowHistory] = useState(false)

  return (
    <header className="topbar">
      <div className="brand"><Radar size={26} />Talent Market Scout</div>
      <div className="actions">
        <span role="status" className="connection" data-connected={connection === 'API connected'}>
          <span />{connection}
        </span>
        <button
          type="button"
          className="api-key-btn"
          data-active={hasCustomApiKey}
          data-missing={serverConfigured === false && !hasCustomApiKey}
          onClick={onOpenApiKey}
        >
          <KeyRound size={15} aria-hidden="true" />
          {hasCustomApiKey ? 'Custom Key' : 'API Key'}
          <span className="api-key-dot" aria-hidden="true" />
        </button>
        {recentThreads.length > 0 && (
          <div className="history-menu">
            <button
              type="button"
              aria-expanded={showHistory}
              onClick={() => setShowHistory(prev => !prev)}
            >
              <History size={15} aria-hidden="true" />
              Saved ({recentThreads.length})
            </button>
            {showHistory && (
              <div className="history-popover" role="menu" aria-label="Saved research runs">
                {recentThreads.map(item => (
                  <button
                    key={item.thread_id}
                    type="button"
                    role="menuitem"
                    className="history-item"
                    data-active={item.thread_id === activeThreadId}
                    disabled={threadSwitchDisabled}
                    onClick={() => {
                      setShowHistory(false)
                      onOpenThread(item.thread_id)
                    }}
                  >
                    <strong>{item.title}</strong>
                    <span>
                      {item.artifact_count > 0
                        ? `${item.artifact_count} brief${item.artifact_count === 1 ? '' : 's'}`
                        : item.status.replace('_', ' ')}
                      {' · '}
                      {item.source === 'adzuna' ? 'Live' : 'Sample'}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
        {hasArtifacts && !panelOpen && (
          <button type="button" className="artifact-reopen" onClick={onOpenArtifactPanel}>
            <PanelRightOpen size={16} aria-hidden="true" />
            Artifact{artifactVersion ? ` (v${artifactVersion})` : ''}
          </button>
        )}
        {started && <button disabled={busy} onClick={() => { setShowHistory(false); onReset() }}><Plus size={16} /> New chat</button>}
      </div>
    </header>
  )
}
