import { ArrowUpRight, Download, FileText, Maximize2, Minimize2, PanelRightClose, Printer, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Brief, sections } from './market-brief'
import { downloadReport, type BriefArtifact } from './report-data'
import { SavedSearchTools } from '../components/search/search-tools'

export function ArtifactCard({
  artifact,
  active,
  panelOpen,
  onOpen,
}: {
  artifact: BriefArtifact
  active: boolean
  panelOpen: boolean
  onOpen: (artifactId: string) => void
}) {
  const { brief } = artifact
  const isViewing = active && panelOpen
  return (
    <>
      <SavedSearchTools artifact={artifact} compact />
      <button
        type="button"
        className="artifact-card"
        data-active={isViewing}
        onClick={() => onOpen(artifact.id)}
      >
        <span className="artifact-card-icon" aria-hidden="true">
          <FileText size={18} />
        </span>
        <span className="artifact-card-body">
          <span className="artifact-card-top">
            <span className="artifact-version">v{artifact.version}</span>
            <strong>{artifact.title}</strong>
          </span>
          <span className="artifact-card-meta">
            {brief.posting_count.toLocaleString()} postings · {brief.hiring_outlook.label} · Last {brief.analysis_window_days}d
          </span>
        </span>
        <span className="artifact-card-action">
          {isViewing ? 'Viewing' : 'Open'}
          <ArrowUpRight size={14} aria-hidden="true" />
        </span>
      </button>
    </>
  )
}

export function ArtifactPanel({
  artifacts,
  activeArtifactId,
  onSelect,
  onClose,
}: {
  artifacts: BriefArtifact[]
  activeArtifactId: string | null
  onSelect: (artifactId: string) => void
  onClose: () => void
}) {
  const active = artifacts.find(item => item.id === activeArtifactId) ?? artifacts[artifacts.length - 1]
  const [expanded, setExpanded] = useState(false)
  const menu = useRef<HTMLDetailsElement>(null)
  const [section, setSection] = useState('overview')

  function navigate(id: string) {
    const target = document.getElementById('report-' + id)
    target?.focus({preventScroll: true})
    target?.scrollIntoView({block: 'start'})
    setSection(id)
  }

  useEffect(() => {
    setSection('overview')
    if (menu.current) menu.current.open = false
  }, [active?.id])

  useEffect(() => {
    function dismiss(event: MouseEvent) {
      if (menu.current && !menu.current.contains(event.target as Node)) menu.current.open = false
    }
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key !== 'Escape') return
      if (menu.current?.open) menu.current.open = false
      else if (expanded) setExpanded(false)
      else if (window.innerWidth < 960) onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    window.addEventListener('click', dismiss)
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
      window.removeEventListener('click', dismiss)
    }
  }, [onClose, expanded])

  if (!active) return null

  return (
    <>
      <div className="artifact-backdrop" aria-hidden="true" onClick={onClose} />
      <aside className="artifact-pane" data-expanded={expanded} aria-label="Market brief artifact panel">
        <div className="artifact-toolbar">
          <div className="artifact-toolbar-title">
            <FileText size={16} aria-hidden="true" />
            <span>Market brief</span>
            {artifacts.length === 1 && <span className="artifact-version">v{active.version}</span>}
          </div>
            {artifacts.length > 1 && (
              <div className="artifact-tabs" role="tablist" aria-label="Brief versions">
                {artifacts.map(item => (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={item.id === active.id}
                    className="artifact-tab"
                    data-active={item.id === active.id}
                    title={item.title}
                    onClick={() => onSelect(item.id)}
                  >
                    v{item.version} · {item.brief.location}
                  </button>
                ))}
              </div>
            )}
          <div className="artifact-toolbar-actions">
            <button type="button" aria-label="Print or save PDF" title="Print or save PDF" onClick={() => window.print()}>
              <Printer size={15} /><span>Print</span>
            </button>
            <details className="export-menu" ref={menu}>
              <summary aria-label="Export report"><Download size={15} /><span>Export</span></summary>
              <div>
                {(['json', 'md'] as const).map(ext => (
                  <button key={ext} type="button" onClick={() => {
                    downloadReport(active, ext)
                    if (menu.current) menu.current.open = false
                  }}>{ext === 'json' ? 'JSON' : 'Markdown'}</button>
                ))}
              </div>
            </details>
            <button type="button" aria-label={expanded ? 'Exit fullscreen' : 'Expand report'} aria-pressed={expanded}
              onClick={() => setExpanded(!expanded)}>
              {expanded ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
            </button>
            <button
              type="button"
              className="artifact-close"
              aria-label="Close artifact panel"
              onClick={onClose}
            >
              <PanelRightClose size={16} className="desktop-only" aria-hidden="true" />
              <X size={16} className="mobile-only" aria-hidden="true" />
            </button>
          </div>
        </div>
        <nav className="report-nav" aria-label="Report sections">
          <select aria-label="Jump to report section" value={section} onChange={event => navigate(event.target.value)}>
            {sections.map(([id, label]) => <option value={id} key={id}>{label}</option>)}
          </select>
          {sections.map(([id, label]) => (
            <button type="button" key={id} aria-current={section === id ? 'location' : undefined}
              onClick={() => navigate(id)}>{label}</button>
          ))}
        </nav>
        <div className="artifact-scroll" key={active.id} onScroll={event => {
          const scroll = event.currentTarget
          const top = scroll.getBoundingClientRect().top + 48
          const current = sections.filter(([id]) => (document.getElementById('report-' + id)?.getBoundingClientRect().top ?? Infinity) <= top)
          setSection(scroll.scrollTop + scroll.clientHeight >= scroll.scrollHeight - 1
            ? 'evidence' : current.at(-1)?.[0] ?? 'overview')
        }}>
          <Brief artifact={active} />
        </div>
      </aside>
    </>
  )
}
