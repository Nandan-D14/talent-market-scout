import { useRef, useState, type ReactNode } from 'react'
import { ArrowUpRight, MapPin } from 'lucide-react'
import { Bars, Disclosure, Finding, PayRange } from './report-charts'
import { ageBands, EvidenceExplorer, type Filter } from './evidence-explorer'
import { EXTRACTION_LABELS, formatMoney, formatPct, type BriefArtifact, type RunNotes } from './report-data'
import { SavedSearchTools } from '../components/search/search-tools'

export const sections = [
  ['overview', 'Overview'], ['demand', 'Demand'], ['pay', 'Compensation'],
  ['skills', 'Skills'], ['recommendations', 'Recommendations'], ['evidence', 'Evidence'],
] as const

function ReportSection({ index, title, children }: { index: number; title: string; children: ReactNode }) {
  return <section className="report-section" tabIndex={-1} id={'report-' + sections[index][0]}>
    <h3><span>0{index}</span>{title}</h3>
    {children}
  </section>
}

function Method({ title, children }: { title: string; children: ReactNode }) {
  return <div className="report-method">
    <details><summary>{title}</summary><div>{children}</div></details>
    <div className="print-method"><h4>{title}</h4>{children}</div>
  </div>
}

function NotesList({ items }: { items?: string[] }) {
  return items?.length ? <ul>{items.map((item, i) => <li key={i}>{item}</li>)}</ul> : null
}

function describePlan(plan: NonNullable<RunNotes['approved_plan']>) {
  return [plan.titles.join(', '), plan.location, plan.country?.toUpperCase(), 'Up to ' + plan.max_days + ' days',
    plan.seniority, plan.work_arrangement, plan.preferred_currency].filter(Boolean).join(' · ')
}

function Methodology({ artifact, legacy }: { artifact: BriefArtifact; legacy: boolean }) {
  const { run_notes: notes, compensation: pay, insights } = artifact.brief
  return <>
    <Method title="Salary calculations">
      <p>{pay.disclosed_count} employer disclosures · {pay.comparable_count} comparable salaries · {pay.predicted_excluded_count} predicted estimates excluded.</p>
      {legacy ? <p>Individual conversion details were not saved in this version.</p> :
        <p>At least three comparable salaries are required. We use the median and inclusive 25th and 75th percentiles of annualized values in a single currency.</p>}
      <NotesList items={pay.conversion_assumptions} />
    </Method>
    <Method title="Confidence methodology">
      {!legacy && <>
        <p>Demand depends on sample size and the availability of employer names and dates. Pay confidence reflects the count, coverage and spread of comparable salaries.</p>
        <p>High skill confidence requires 30 postings, 60% coverage and 10 mentions of the leading skill. Medium requires 10 postings, 25% coverage and 3 mentions. Partial searches cap confidence at Medium.</p>
      </>}
      <NotesList items={insights.map(i => i.title + ' · ' + i.confidence + ' — ' + i.rationale)} />
    </Method>
    <Method title="Search history and approved changes">
      <p>{notes.postings_analyzed} postings analysed · {EXTRACTION_LABELS[notes.skill_extraction_method]}</p>
      <NotesList items={notes.clarifications.map(c => c.question + ' → ' + c.answer)} />
      {notes.proposed_plan && <p><strong>Proposed</strong> · {describePlan(notes.proposed_plan)}</p>}
      {notes.approved_plan && <p><strong>Approved</strong> · {describePlan(notes.approved_plan)}</p>}
      <NotesList items={notes.approval_changes} />
      {Boolean(notes.automatic_expansions?.length) && <><strong>Automatic expansions</strong><NotesList items={notes.automatic_expansions} /></>}
      <p>{notes.search_scope}</p>
      <NotesList items={notes.search_expansions?.filter(s => !notes.automatic_expansions?.includes(s))} />
    </Method>
    <Method title="Assumptions and limitations">
      <NotesList items={notes.data_gaps} />
      <NotesList items={notes.assumptions.filter(s => !pay.conversion_assumptions.includes(s))} />
    </Method>
    {artifact.search_attempts.length > 0 && <details className="screen-only">
      <summary>Adzuna tool calls ({artifact.search_attempts.length})</summary>
      <SavedSearchTools artifact={artifact} />
    </details>}
  </>
}

export function Brief({ artifact }: { artifact: BriefArtifact }) {
  const { brief } = artifact
  const { demand, compensation: pay, recommendations: rec, hiring_outlook: outlook, evidence_postings: rows } = brief
  const { recency, posting_count: n } = demand
  const generated = brief.generated_at || artifact.created_at
  const stamp = Date.parse(generated)
  const date = Number.isFinite(stamp) ? new Date(stamp).toLocaleDateString('en-GB',
    { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }) : null
  const country = brief.country && /^[a-z]{2}$/i.test(brief.country)
    ? new Intl.DisplayNames(['en'], {type: 'region'}).of(brief.country.toUpperCase()) : null
  const legacy = !brief.generated_at || rows.some(row => !row.salary_calculation)
  const hasAges = !legacy && rows.every(row => 'age_days' in row)
  const counts = [recency.last_7_days, recency.last_30_days - recency.last_7_days,
    recency.older_than_30_days, recency.undated_postings]
  const byTitle = (name: string) => brief.insights.find(item => item.title === name)
  const skills = brief.insights.find(item => item.category === 'skills')
  const band = rec.salary_band
  const [allSkills, setAllSkills] = useState(false)
  const [drill, setDrill] = useState({ id: 0, filter: {} as Filter })
  const evidence = useRef<HTMLDetailsElement>(null)
  function inspect(filter: Filter) {
    setDrill(previous => ({ id: previous.id + 1, filter }))
    if (evidence.current) {
      evidence.current.open = true
      evidence.current.querySelector('summary')?.focus({preventScroll: true})
      evidence.current.scrollIntoView({ block: 'start' })
    }
  }
  const metrics = [
    ['Job postings', n.toLocaleString(), 'demand'],
    ['Known employers', demand.unique_employer_count.toLocaleString(), 'demand'],
    ['Median annual pay', pay.median == null ? 'Withheld' : formatMoney(pay.median, pay.currency), 'pay'],
    ['Pay disclosure', n ? formatPct(pay.disclosure_rate) : 'N/A', 'pay'],
  ]
  const error = artifact.search_attempts.find(item => item.error)?.error
  return <article className="market-report" aria-labelledby="brief-heading">
    <header id="report-overview" tabIndex={-1}>
      <div className="report-kicker">Talent market intelligence <span>v{artifact.version} · {brief.source === 'adzuna' ? 'Adzuna' : 'Fictional sample'}</span></div>
      <h2 id="brief-heading">{brief.role}</h2>
      <div className="report-meta">
        <span><MapPin size={15} />{[brief.location, country].filter(Boolean).join(', ')}</span>
        <span>Last {brief.analysis_window_days} days</span>
        {date && <span>{date}</span>}
        {[brief.seniority, brief.work_arrangement, brief.preferred_currency].map((v, i) => v && <span key={i}>{v}</span>)}
      </div>
      <div className="report-intro">
        <div><h4>Executive summary</h4><p>{brief.summary}</p></div>
        <div className="report-outlook">
          <h4>Hiring outlook</h4>
          <strong data-level={outlook.label}>{outlook.label}</strong>
          <p>{outlook.reason}</p>
        </div>
      </div>
      {n < 20 && <p className="report-caveat">{!n ? 'No relevant postings. Hiring difficulty cannot be established.' : 'Limited evidence. Fewer than 20 postings support this outlook.'}</p>}
      {error && <p className="report-caveat" role="alert">Partial search results. {error}</p>}
      <div className="report-metrics">
        {metrics.map(([label, value, section]) => <button key={label} type="button" onClick={() => {
          const target = document.getElementById('report-' + section)
          target?.focus({preventScroll: true})
          target?.scrollIntoView()
        }}>
          <strong>{value}</strong><span>{label} <ArrowUpRight size={13} /></span>
        </button>)}
      </div>
    </header>

    <ReportSection index={1} title="Hiring demand">
      <div className="report-columns">
        <Bars title="Posting activity" total={n} disabled={!hasAges} inspect={inspect}
          rows={ageBands.map((name, i) => ({name, count: counts[i], filter: {age: name}}))} />
        <Bars title="Top hiring employers" total={n} inspect={inspect}
          rows={demand.top_employers.map(item => ({name: item.name, count: item.count, filter: {employer: item.name}}))} />
      </div>
      <Finding insight={brief.insights.find(item => item.category === 'demand')} />
      <p className="report-footnote">{n} of {demand.target_postings} target postings · {demand.posting_shortfall > 0
        ? demand.posting_shortfall + ' below target' : 'Target met'}
        {demand.api_reported_count != null && ' · Largest unfiltered API result ' + demand.api_reported_count.toLocaleString()}
        {brief.work_arrangement && demand.work_arrangement_matches != null && ' · ' + demand.work_arrangement_matches + ' mention ' + brief.work_arrangement}
      </p>
    </ReportSection>

    <ReportSection index={2} title="Compensation">
      <div className="report-columns">
        <div><PayRange pay={pay} inspect={inspect} legacy={legacy} />
          <Finding insight={byTitle('Annual compensation benchmark')} /></div>
        <div><Disclosure pay={pay} inspect={inspect} />
          <Finding insight={byTitle('Salary disclosure rate')} /></div>
      </div>
    </ReportSection>

    <ReportSection index={3} title="Skills in demand">
      <div className="report-columns skills-analysis">
        <div>
          <Bars title="Most requested skills" total={n} ranked inspect={inspect}
            rows={brief.top_skills.slice(0, allSkills ? undefined : 8).map(({skill, count}) => ({name: skill, count, filter: {skill}}))} />
          {brief.top_skills.length > 8 && <button className="screen-only more-skills" aria-expanded={allSkills}
            type="button" onClick={() => setAllSkills(!allSkills)}>{allSkills ? 'Show top 8' : 'Show all ' + brief.top_skills.length + ' skills'}</button>}
        </div>
        <div>
          <h4>Skill coverage</h4>
          <strong className="coverage-value">{n && skills ? formatPct(skills.supporting_postings / n) : 'N/A'}</strong>
          <p className="report-footnote">Postings with at least one verified skill. Each skill counts once per posting.</p>
          <Finding insight={skills} />
        </div>
      </div>
    </ReportSection>

    <ReportSection index={4} title="Hiring recommendations">
      <div className="report-advice">
        <div><h4>Suggested job title</h4><strong>{rec.recommended_title}</strong><p>{rec.title_rationale}</p></div>
        <div><h4>Annual salary band</h4><strong>{band.available && band.low != null && band.high != null
          ? formatMoney(band.low, band.currency) + ' – ' + formatMoney(band.high, band.currency) : 'Withheld'}</strong>
          <p>{band.reason}</p></div>
        <div><h4>Skills to highlight</h4><strong>{rec.skills_to_highlight.join(' · ') || 'No verified skills'}</strong>
          <p>{rec.skills_rationale}</p></div>
      </div>
    </ReportSection>

    <ReportSection index={5} title="Evidence and methodology">
      {legacy && <p className="report-caveat">Legacy report. Original results are preserved. Per-posting salary calculations and date filters are unavailable.</p>}
      <details className="screen-only evidence-section" ref={evidence}>
        <summary>Posting evidence ({rows.length})</summary>
        <EvidenceExplorer key={drill.id} rows={rows} initial={drill.filter} hasAges={hasAges} hasCalculations={!legacy} />
      </details>
      <Methodology artifact={artifact} legacy={legacy} />
    </ReportSection>
  </article>
}
