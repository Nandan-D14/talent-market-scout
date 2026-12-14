from datetime import UTC, datetime

from backend.analysis.demand import can_use_recency
from backend.analysis.outlook import permitted_outlooks
from backend.brief import HiringOutlook, JobPosting, MarketBrief
from backend.brief_markdown import render_markdown
from backend.model.skill_extraction import extract_batch_skills
from backend.model.synthesis import summarize_brief
from backend.runs.report_draft import assemble_report_draft, unique_postings
from backend.runs.schemas import BriefArtifact, SearchAttempt, SearchPlan
from backend.runs.state import ReportDraftState, RunState, SkillBatchInput
from backend.runs.support import emit_progress, llm_failure


def analyze_batch(state: SkillBatchInput) -> dict:
    postings = [JobPosting.model_validate(item) for item in state["postings"]]
    batch_index = int(state.get("batch_index", 1))
    total_batches = int(state.get("total_batches", 1))

    emit_progress({
        "stage": "analyzing_batch",
        "status": "started",
        "batch_index": batch_index,
        "total_batches": total_batches,
        "batch_size": len(postings),
        "message": f"Extracting skills — batch {batch_index} of {total_batches}…",
    })

    evidence = {}
    extracted, reason = extract_batch_skills(state["postings"], evidence=evidence)
    if extracted is None:
        emit_progress({
            "stage": "analyzing_batch",
            "status": "failed",
            "batch_index": batch_index,
            "total_batches": total_batches,
            "batch_size": len(postings),
            "message": f"Skill batch {batch_index} of {total_batches} failed",
        })
        return {"batch_extractions": [{
            "batch_index": batch_index,
            "posting_skills": {},
            "skill_evidence": {},
            "llm_failed": True,
            "failure_reason": reason,
        }]}
    emit_progress({
        "stage": "analyzing_batch",
        "status": "done",
        "batch_index": batch_index,
        "total_batches": total_batches,
        "batch_size": len(postings),
        "used_fallback": False,
        "message": f"Completed skill batch {batch_index} of {total_batches}",
    })
    return {"batch_extractions": [{
        "batch_index": batch_index,
        "posting_skills": extracted,
        "skill_evidence": evidence,
        "llm_failed": False,
        "failure_reason": None,
    }]}


def aggregate_metrics(state: ReportDraftState) -> dict:
    plan = SearchPlan.model_validate(state["search_plan"])
    notices = list(state.get("notices", []))
    deduped_postings = unique_postings(state.get("postings", []))

    emit_progress({
        "stage": "aggregating",
        "postings": len(deduped_postings),
        "message": f"Computing demand, compensation & confidence metrics across {len(deduped_postings)} postings…",
    })

    # Merge batch skill extractions keyed by posting ID.
    extractions = state.get("batch_extractions", [])
    failed_batches = [batch for batch in extractions if batch.get("llm_failed")]
    if failed_batches:
        reasons = [str(batch["failure_reason"]) for batch in failed_batches if batch.get("failure_reason")]
        return {"llm_error": llm_failure("skill extraction", reasons[0] if reasons else None), "draft_brief": None}

    brief = assemble_report_draft(state, plan, deduped_postings, notices, datetime.now(UTC))
    return {"draft_brief": brief.model_dump(), "notices": notices, "llm_error": None}


def build_brief(state: RunState) -> dict:
    brief = MarketBrief.model_validate(state["draft_brief"])
    plan = SearchPlan.model_validate(state["search_plan"])
    notices = list(state["notices"])
    attempts = state.get("search_attempts", [])
    role, location = brief.role, brief.location
    demand, outlook = brief.demand, brief.hiring_outlook
    emit_progress({
        "stage": "summarizing",
        "role": role,
        "location": location,
        "message": f"Writing market brief summary for {role} in {location}…",
    })
    synthesis = summarize_brief({
        "source": brief.source, "role": role, "location": location,
        "demand": demand.model_dump(),
        "compensation": brief.compensation.model_dump(),
        "top_skills": [item.model_dump() for item in brief.top_skills[:5]],
        "recommendations": brief.recommendations.model_dump(),
        "allowed_outlooks": permitted_outlooks(demand, partial=any(item.get("error") for item in attempts)),
        "use_recent_activity": can_use_recency(demand),
        "data_gaps": brief.run_notes.data_gaps,
    })
    if synthesis is None:
        return {"llm_error": llm_failure("market brief synthesis"), "draft_brief": None}

    brief.summary = synthesis.summary
    brief.summary_source = "llm"
    finding_by_title = {
        "Hiring volume and recency": synthesis.demand_finding,
        "Salary disclosure rate": synthesis.disclosure_finding,
        "Annual compensation benchmark": synthesis.compensation_finding,
        "Top requested skills": synthesis.skills_finding,
    }
    for insight in brief.insights:
        if insight.title in finding_by_title:
            insight.finding = finding_by_title[insight.title]
    brief.recommendations.title_rationale = synthesis.title_rationale
    brief.recommendations.skills_rationale = synthesis.skills_rationale
    brief.recommendations.salary_band.reason = synthesis.salary_band_reason
    outlook = HiringOutlook(
        label=synthesis.hiring_outlook_label,
        reason=synthesis.hiring_outlook_reason,
    )
    brief.hiring_outlook = outlook
    brief.run_notes.assumptions.append(
        "The model composed the brief from verified market facts. Salary quartiles use inclusive interpolation."
    )
    markdown = render_markdown(brief)
    artifacts = list(state.get("artifacts", []))
    version = len(artifacts) + 1
    artifact_id = f"brief-{version}"
    artifact = BriefArtifact(
        id=artifact_id,
        original_request=state["request"].copy(),
        approved_plan=SearchPlan.model_validate(state["approved_search"]) if state.get("approved_search") else plan,
        version=version,
        title=f"{role} — {location}",
        created_at=brief.generated_at or datetime.now(UTC).isoformat(),
        search_attempts=[SearchAttempt.model_validate(item) for item in attempts],
        brief=brief,
        brief_markdown=markdown,
    )
    artifacts.append(artifact.model_dump())

    history = list(state.get("history", []))
    posting_word = "posting" if demand.posting_count == 1 else "postings"
    history.append({
        "sender": "assistant",
        "text": (
            f"Market brief v{version} for {role} in {location} is ready "
            f"({demand.posting_count:,} unique {posting_word}; outlook: {outlook.label}). "
            "Inspect it in the artifact panel, ask a follow-up question, or refine the search."
        ),
        "artifact_id": artifact_id,
    })

    return {
        "phase": "completed",
        "draft_brief": None,
        "brief": brief.model_dump(),
        "artifacts": artifacts,
        "active_artifact_id": artifact_id,
        "history": history,
        "notices": notices,
        "llm_error": None,
    }
