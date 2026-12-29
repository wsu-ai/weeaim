"""Archiving a venture, and its single-file export.

Archiving is in place: the venture gets archived_at and every row it owns --
all stages' answers and revisions, AI content and research runs, persona
chats, agent runs, documents and stored files -- stays where it is, under the
same row-level security. _load_venture hides archived ventures everywhere;
restoring clears archived_at and everything is back.

The export gathers the whole venture, all stages in order, into one JSON
document. Runs in the caller's RLS scope (set by _load_venture).
"""

import re
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    AgentRun,
    AgentRunStep,
    AIRun,
    Document,
    EvidenceLink,
    EvidenceRecord,
    HypothesisVersion,
    IdeaVersion,
    PersonaMessage,
    FacultyFeedback,
    DfvAssessment,
    Experiment,
    ExperimentObservation,
    ExperimentVersion,
    Consent,
    Respondent,
    Risk,
    Venture,
    WizardResponse,
    WizardResponseRevision,
    WizardStage,
)
from app.models.agent import ACTIVE_STATUSES

EXPORT_FORMAT = "weeaim.venture_archive.v1"


def _iso_date(value) -> str | None:
    return value.isoformat() if value else None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


async def cancel_active_agent_runs(session: AsyncSession, venture: Venture) -> None:
    now = datetime.now(UTC)
    await session.execute(
        update(AgentRun)
        .where(AgentRun.venture_id == venture.id, AgentRun.status.in_(ACTIVE_STATUSES))
        .values(status="cancelled", finished_at=now, pending_call_id=None, error="venture_archived")
    )


async def export_venture(session: AsyncSession, venture: Venture) -> dict:
    stages = (await session.execute(select(WizardStage).order_by(WizardStage.number))).scalars().all()
    responses = {
        r.wizard_stage_id: r
        for r in (
            await session.execute(select(WizardResponse).where(WizardResponse.venture_id == venture.id))
        ).scalars()
    }
    revisions: dict = {}
    for rev in (
        await session.execute(
            select(WizardResponseRevision)
            .where(WizardResponseRevision.venture_id == venture.id)
            .order_by(WizardResponseRevision.version_number)
        )
    ).scalars():
        revisions.setdefault(rev.wizard_response_id, []).append(
            {
                "version": rev.version_number,
                "status": rev.status,
                "answers": rev.answers,
                "saved_at": _iso(rev.created_at),
            }
        )

    stage_entries = []
    for stage in stages:
        response = responses.get(stage.id)
        stage_entries.append(
            {
                "number": stage.number,
                "slug": stage.slug,
                "title_en": stage.title_en,
                "title_ko": stage.title_ko,
                "status": response.status if response else "not_started",
                "answers": response.answers if response else {},
                "ai_content": response.ai_analysis if response else None,
                "completed_at": _iso(response.completed_at) if response else None,
                "updated_at": _iso(response.updated_at) if response else None,
                "revisions": revisions.get(response.id, []) if response else [],
            }
        )

    async def rows(model, *order):
        return (
            await session.execute(select(model).where(model.venture_id == venture.id).order_by(*order))
        ).scalars().all()

    agent_runs = await rows(AgentRun, AgentRun.created_at)
    steps: dict = {}
    if agent_runs:
        for step in (
            await session.execute(
                select(AgentRunStep)
                .where(AgentRunStep.run_id.in_([r.id for r in agent_runs]))
                .order_by(AgentRunStep.seq)
            )
        ).scalars():
            steps.setdefault(step.run_id, []).append(
                {"seq": step.seq, "kind": step.kind, "tool": step.tool_name, "arguments": step.arguments}
            )

    return {
        "format": EXPORT_FORMAT,
        "exported_at": datetime.now(UTC).isoformat(),
        "venture": {
            "id": str(venture.id),
            "title": venture.title,
            "original_idea": venture.original_idea,
            "current_idea_statement": venture.current_idea_statement,
            "industry": venture.industry,
            "geography": venture.geography,
            "created_at": _iso(venture.created_at),
            "archived_at": _iso(venture.archived_at),
        },
        "idea_versions": [
            {"version": v.version_number, "idea": v.idea_text, "interpretation": v.structured_interpretation,
             "created_at": _iso(v.created_at)}
            for v in await rows(IdeaVersion, IdeaVersion.version_number)
        ],
        "stages": stage_entries,
        "research_runs": [
            {"operation": r.operation, "status": r.status, "model": r.model, "created_at": _iso(r.created_at),
             "output": r.output_payload}
            for r in await rows(AIRun, AIRun.created_at)
        ],
        "persona_chats": [
            {"persona_id": m.persona_id, "role": m.role, "content": m.content, "created_at": _iso(m.created_at)}
            for m in await rows(PersonaMessage, PersonaMessage.created_at, PersonaMessage.id)
        ],
        "agent_runs": [
            {"stage": r.stage_slug, "status": r.status, "proposed_answers": r.proposed_answers,
             "created_at": _iso(r.created_at), "steps": steps.get(r.id, [])}
            for r in agent_runs
        ],
        # Evidence keeps its fixed origin in the export, so synthetic records
        # stay labeled synthetic outside the app too (SRS E01-01).
        "evidence": [
            {"id": str(e.id), "origin": e.origin, "review_state": e.review_state, "statement": e.statement,
             "source_title": e.source_title, "source_url": e.source_url, "observed_at": _iso_date(e.observed_at),
             "method": e.method, "sample_size": e.sample_size, "persona_id": e.persona_id,
             "created_at": _iso(e.created_at)}
            for e in await rows(EvidenceRecord, EvidenceRecord.created_at, EvidenceRecord.id)
        ],
        "hypothesis_versions": [
            {"id": str(v.id), "hypothesis_id": str(v.hypothesis_id), "version": v.version_no, "claim": v.claim,
             "metric": v.metric, "threshold": v.threshold, "falsification_condition": v.falsification_condition,
             "impact": v.impact, "uncertainty": v.uncertainty, "created_at": _iso(v.created_at)}
            for v in await rows(HypothesisVersion, HypothesisVersion.hypothesis_id, HypothesisVersion.version_no)
        ],
        "evidence_links": [
            {"evidence_id": str(l.evidence_id), "hypothesis_version_id": str(l.hypothesis_version_id),
             "polarity": l.polarity, "rationale": l.rationale}
            for l in await rows(EvidenceLink, EvidenceLink.created_at, EvidenceLink.id)
        ],
        # Respondents are pseudonymous (codes only); consent history and the
        # risk register travel with the venture.
        "respondents": [
            {"id": str(r.id), "code": r.code, "segment": r.segment, "eligibility": r.eligibility}
            for r in await rows(Respondent, Respondent.number)
        ],
        "consents": [
            {"respondent_id": str(c.respondent_id), "purpose": c.purpose, "scope": c.scope,
             "captured_at": _iso(c.captured_at), "withdrawn_at": _iso(c.withdrawn_at)}
            for c in await rows(Consent, Consent.captured_at, Consent.id)
        ],
        "risks": [
            {"title": r.title, "lens": r.lens, "category": r.category, "severity": r.severity,
             "residual_severity": r.residual_severity, "mitigation": r.mitigation, "status": r.status}
            for r in await rows(Risk, Risk.created_at, Risk.id)
        ],
        # Registered experiments keep their versions and observations; DFV
        # assessments keep the AI original and every human re-rating.
        "experiments": [
            {"id": str(e.id), "key": e.key, "title": e.title, "state": e.state, "source": e.source,
             "registered_at": _iso(e.registered_at)}
            for e in await rows(Experiment, Experiment.number)
        ],
        "experiment_versions": [
            {"experiment_id": str(v.experiment_id), "version": v.version_no, "metric": v.metric,
             "comparator": v.comparator, "pass_threshold": str(v.pass_threshold), "sample_size": v.sample_size,
             "amendment_reason": v.amendment_reason, "created_at": _iso(v.created_at)}
            for v in await rows(ExperimentVersion, ExperimentVersion.experiment_id, ExperimentVersion.version_no)
        ],
        "experiment_observations": [
            {"version_id": str(o.experiment_version_id), "evidence_id": str(o.evidence_id), "value": str(o.value),
             "sample_n": o.sample_n, "created_at": _iso(o.created_at)}
            for o in await rows(ExperimentObservation, ExperimentObservation.created_at, ExperimentObservation.id)
        ],
        "dfv_assessments": [
            {"criterion": a.criterion, "rating": a.rating, "assessor_kind": a.assessor_kind, "reason": a.reason,
             "evidence_ids": [str(i) for i in a.evidence_ids], "created_at": _iso(a.created_at)}
            for a in await rows(DfvAssessment, DfvAssessment.created_at, DfvAssessment.id)
        ],
        "faculty_feedback": [
            {"stage": f.stage_slug, "body": f.body, "created_at": _iso(f.created_at)}
            for f in await rows(FacultyFeedback, FacultyFeedback.created_at, FacultyFeedback.id)
        ],
        "documents": [
            {"filename": d.original_filename, "mime_type": d.mime_type, "size_bytes": d.size_bytes,
             "uploaded_at": _iso(d.created_at)}
            for d in await rows(Document, Document.created_at)
            if d.deleted_at is None
        ],
    }


def export_filename(venture: Venture) -> str:
    """ASCII-only, e.g. weeaim-archive-korean-recipe-cooking.json."""
    slug = re.sub(r"[^a-z0-9]+", "-", venture.title.lower()).strip("-")[:60] or "venture"
    return f"weeaim-archive-{slug}.json"
