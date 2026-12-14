import { ArtifactCard } from '../../reports/artifact-panel'
import type { BriefArtifact } from '../../reports/report-data'
import type { StreamJobSample, StreamProgressEvent } from '../../runs/stream'
import type { ApprovalPayload, Run, Turn } from '../../runs/types'
import { PlanEditor } from '../search/search-plan'
import { AIConversation, AILoader, AIMessage } from './smooth-ui'

type RunConversationProps = {
  run: Run | null
  history: Turn[]
  started: boolean
  restoring: boolean
  busy: boolean
  mutationStatus: string
  mutationError?: string
  streamError?: string
  streamEvents: StreamProgressEvent[]
  streamSamples: StreamJobSample[]
  artifacts: BriefArtifact[]
  activeArtifact: BriefArtifact | null
  panelOpen: boolean
  openArtifact: (artifactId: string) => void
  approveWithStream: (threadId: string, payload: ApprovalPayload) => Promise<void>
  onOpenApiKey: () => void
}

export function RunConversation({
  run, history, started, restoring, busy, mutationStatus, mutationError,
  streamError, streamEvents, streamSamples, artifacts, activeArtifact,
  panelOpen, openArtifact, approveWithStream, onOpenApiKey,
}: RunConversationProps) {
  const artifactMap = new Map(artifacts.map(item => [item.id, item]))
  const hasLinkedArtifactTurn = history.some(turn => Boolean(turn.artifact_id && artifactMap.has(turn.artifact_id)))

  return (
    <>
      {restoring ? (
        <div className="messages">
          <AIMessage from="assistant"><AILoader label="Restoring saved run" /></AIMessage>
        </div>
      ) : started ? (
        <AIConversation contentKey={history.length + ':' + mutationStatus + ':' + artifacts.length}>
          <div className="messages" role="log" aria-label="Market research conversation">
            {history.map((turn, index) => {
              const linkedArtifact = turn.artifact_id ? artifactMap.get(turn.artifact_id) : undefined
              return (
                <AIMessage key={index} from={turn.from}>
                  <div className="turn-text">{turn.text}</div>
                  {linkedArtifact && (
                    <ArtifactCard
                      artifact={linkedArtifact}
                      active={activeArtifact?.id === linkedArtifact.id}
                      panelOpen={panelOpen}
                      onOpen={openArtifact}
                    />
                  )}
                </AIMessage>
              )
            })}
            {!hasLinkedArtifactTurn && activeArtifact && (
              <AIMessage from="assistant">
                <ArtifactCard
                  artifact={activeArtifact}
                  active
                  panelOpen={panelOpen}
                  onOpen={openArtifact}
                />
              </AIMessage>
            )}
            {run?.notices.map(notice => <p key={notice} className="run-notice">{notice}</p>)}
            {run?.source !== 'sample' && run?.status === 'needs_approval' && (
              <AIMessage from="assistant">
                <PlanEditor
                  key={run.thread_id + ':' + run.search_plan.titles.join('|') + ':' + run.search_plan.location + ':' + run.search_plan.max_days}
                  threadId={run.thread_id}
                  plan={run.search_plan}
                  busy={busy}
                  error={streamError ?? mutationError}
                  streamEvents={streamEvents}
                  streamSamples={streamSamples}
                  onApprove={payload => void approveWithStream(run.thread_id, payload)}
                  onOpenApiKey={() => onOpenApiKey()}
                />
              </AIMessage>
            )}
            {busy && run?.status !== 'needs_approval' && (
              <AIMessage from="assistant">
                <AILoader label={
                  run?.status === 'completed'
                    ? 'Checking evidence & routing follow-up'
                    : 'Reading your request'
                } />
              </AIMessage>
            )}
          </div>
        </AIConversation>
      ) : (
        <div className="intro">
          <div className="orb" aria-hidden="true" />
          <h1>Which market should we scout?</h1>
          <p>Describe who you’re hiring and where. Review the search plan before I check live postings.</p>
        </div>
      )}
    </>
  )
}
