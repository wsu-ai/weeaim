"""Stage 15 (Decision & roadmap): the decision dossier and its rules.

Deterministic application code (CLAUDE.md): the dossier gathers the current
state of the venture -- stage progress, DFV rubric scores, experiment
outcomes, financials and seed capital, the hypothesis backlog and the
evidence ledger -- and decides which choices are available. The founder
makes and owns the decision (SRS S15-01/02, E09-01); no AI output can make
or finalize it.

"Proceed with a scoped pilot" is only available when every critical
experiment has passed, at least one reviewed, real (non-synthetic)
evidence record exists, gates G1-G5 have passed and no critical risk is
unresolved (app/evidence/gates.py). Validate further, pivot, hold and stop are always
available. A planned raise funding the losses is never a reason to proceed:
the dossier says so when an operating loss remains.
"""

import hashlib
import json
import uuid
from collections import Counter
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.evidence import dfv_rubric, gates, ledger
from app.evidence import experiments as experiment_rules
from app.models import EvidenceRecord, Venture, WizardResponse
from app.wizard import validation_plan

CHOICES = ("proceed_pilot", "validate_further", "pivot", "hold", "stop")
MIN_RATIONALE_CHARS = 50
BACKLOG_IN_DOSSIER = 10


def _analysis(responses: dict[str, WizardResponse], slug: str) -> dict:
    response = responses.get(slug)
    return response.ai_analysis if response is not None and isinstance(response.ai_analysis, dict) else {}


def _answers(responses: dict[str, WizardResponse], slug: str) -> dict:
    response = responses.get(slug)
    return response.answers if response is not None and isinstance(response.answers, dict) else {}


def _experiments(responses: dict[str, WizardResponse]) -> dict:
    experiments = [e for e in _analysis(responses, "validation_plan").get("experiments") or [] if isinstance(e, dict) and e.get("id")]
    outcomes = _answers(responses, "validation_plan").get("experiment_outcomes") or {}
    summary = validation_plan.summarize(experiments, outcomes) if experiments else {
        "counts": {outcome: 0 for outcome in validation_plan.OUTCOMES},
        "decision_signal": "not_started",
    }
    critical = [
        {"id": e["id"], "title": str(e.get("title") or e["id"])[:200],
         "outcome": outcomes.get(e["id"], "not_run")}
        for e in experiments
        if e.get("critical")
    ]
    return {"total": len(experiments), **summary, "critical": critical}


def _dfv(responses: dict[str, WizardResponse]) -> dict | None:
    analysis = _analysis(responses, "dfv_assessment")
    if not analysis.get("scores"):
        return None
    # Rubric scores, not probabilities of success (SRS S09-01).
    return {"scores": analysis["scores"], "verdict": analysis.get("verdict"), "kind": "rubric_score"}


def _finance(responses: dict[str, WizardResponse]) -> dict | None:
    projection = _answers(responses, "financial_analysis").get("projection")
    if not isinstance(projection, dict):
        return None
    metrics = projection.get("metrics") or {}
    keys = (
        "currency", "seed_required", "reserve", "trough_month", "trough_balance", "runway_months",
        "operating_break_even_month", "closing_cash", "seed_covered_by_planned_raise",
    )
    return {
        "metrics": {key: metrics.get(key) for key in keys},
        "unit_economics": projection.get("unit_economics"),
        "warnings": projection.get("warnings") or [],
    }


async def build_dossier(
    session: AsyncSession, venture: Venture, responses: dict[str, WizardResponse], stage_slugs: list[str]
) -> dict:
    evidence = list(
        (await session.execute(select(EvidenceRecord).where(EvidenceRecord.venture_id == venture.id))).scalars()
    )
    gate_context = await gates.load_context(session, venture, responses)
    pairs, links = gate_context.pairs, gate_context.links
    gate_results = gates.evaluate_gates(gate_context)
    blockers = gates.blocking_risks(gate_context.risks)
    key_by_version = {v.id: h.stable_key for h, v in pairs}

    qualifying = [e for e in evidence if ledger.qualifies(e)]
    contradictions = [
        {"hypothesis": key_by_version[link.hypothesis_version_id], "evidence_id": str(record.id),
         "statement": record.statement[:300], "origin": record.origin, "qualifies": ledger.qualifies(record)}
        for link, record in links
        if link.polarity == "contradicts" and record.review_state != "withdrawn"
    ]
    # Only registered experiments count (SRS E08); the Stage 12 typed-in
    # results are reported separately as unverified.
    experiments = {**experiment_rules.summarize_registry(gate_context.registry),
                   "legacy_unverified": _experiments(responses)}
    rubric = await dfv_rubric.evaluate_venture(session, venture)
    finance = _finance(responses)

    proceed_reasons: list[str] = []
    if not experiments["critical"]:
        proceed_reasons.append("no_critical_experiments")
    elif any(c["outcome"] != "passed" for c in experiments["critical"]):
        proceed_reasons.append("critical_experiments_not_passed")
    if not qualifying:
        proceed_reasons.append("no_qualifying_real_evidence")
    # Proceed-to-pilot needs the applicable gates passed (SRS G6); an open
    # critical risk is a mandatory block (G3, AT-06).
    if blockers:
        proceed_reasons.append("critical_risk_unresolved")
    proceed_reasons += [
        f"gate_not_passed:{g['id']}"
        for g in gate_results["gates"]
        if g["id"] != "G6" and g["state"] != "passed"
    ]

    warnings: list[str] = []
    if finance and "operating_loss_remains" in finance["warnings"]:
        warnings.append("operating_loss_remains")
    if finance and finance["metrics"].get("seed_covered_by_planned_raise") is False:
        warnings.append("seed_not_covered")
    if contradictions:
        warnings.append("contradicting_evidence")
    if any(h.state == "stale" for h, _ in pairs):
        warnings.append("stale_hypotheses")

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "stages": [
            {"slug": slug, "status": responses[slug].status if slug in responses else "not_started"}
            for slug in stage_slugs
        ],
        "dfv": _dfv(responses),
        # The evidence-linked rubric (E07): score and coverage kept apart.
        "dfv_rubric": (
            {"overall": rubric["overall"], "dimensions": rubric["dimensions"], "coverage": rubric["coverage"],
             "unsupported": rubric["unsupported"], "unknown": rubric["unknown"], "kind": "rubric_score",
             "rubric": rubric["rubric"]["key"]}
            if rubric["assessed"] else None
        ),
        "experiments": experiments,
        "finance": finance,
        "evidence": {
            "total": len(evidence),
            "qualifying": len(qualifying),
            "by_origin_group": dict(Counter(ledger.ORIGIN_GROUP[e.origin] for e in evidence)),
            "by_review_state": dict(Counter(e.review_state for e in evidence)),
        },
        "hypotheses": {
            "total": len(pairs),
            "by_state": dict(Counter(h.state for h, _ in pairs)),
            "backlog": [
                {"key": h.stable_key, "claim": v.claim[:300], "state": h.state, "risk_score": ledger.risk_score(v)}
                for h, v in ledger.rank_backlog(pairs)[:BACKLOG_IN_DOSSIER]
            ],
        },
        "contradictions": contradictions,
        "gates": gate_results,
        "risks": {
            "total": len(gate_context.risks),
            "blocking": [
                {"id": str(r.id), "title": r.title, "lens": r.lens, "residual_severity": r.residual_severity,
                 "status": r.status}
                for r in blockers
            ],
        },
        "choices": {
            choice: {"available": not (choice == "proceed_pilot" and proceed_reasons),
                     "reasons": proceed_reasons if choice == "proceed_pilot" else []}
            for choice in CHOICES
        },
        "warnings": warnings,
    }


def dossier_hash(dossier: dict) -> str:
    return hashlib.sha256(json.dumps(dossier, sort_keys=True, default=str).encode()).hexdigest()


async def finalize_answers(
    session: AsyncSession,
    venture: Venture,
    answers: dict,
    responses: dict[str, WizardResponse],
    stage_slugs: list[str],
    complete: bool,
) -> dict:
    """Checks the decision against the current dossier and freezes the
    dossier into the answers when the decision is submitted. Raises 422
    when the choice isn't available or the decision is incomplete."""
    finalized = {**answers, "dossier_snapshot": None, "dossier_hash": None, "decided_at": None}
    for item in finalized.get("roadmap_items") or []:
        item["id"] = item.get("id") or str(uuid.uuid4())

    dossier = await build_dossier(session, venture, responses, stage_slugs)
    choice = finalized.get("choice")
    if choice and not dossier["choices"][choice]["available"]:
        raise HTTPException(
            status_code=422,
            detail={"detail": "decision_choice_unavailable", "choice": choice,
                    "reasons": dossier["choices"][choice]["reasons"]},
        )
    if complete:
        problems = []
        if not choice:
            problems.append("choice_required")
        if len((finalized.get("rationale") or "").strip()) < MIN_RATIONALE_CHARS:
            problems.append("rationale_too_short")
        if problems:
            raise HTTPException(status_code=422, detail={"detail": "decision_incomplete", "problems": problems})
        # Only evidence that exists in this venture's ledger can be cited.
        known = {str(evidence_id) for evidence_id in (
            await session.execute(select(EvidenceRecord.id).where(EvidenceRecord.venture_id == venture.id))
        ).scalars()} if finalized.get("evidence_ids") else set()
        finalized["evidence_ids"] = [i for i in finalized.get("evidence_ids") or [] if i in known]
        finalized["dossier_snapshot"] = dossier
        finalized["dossier_hash"] = dossier_hash(dossier)
        finalized["decided_at"] = dossier["generated_at"]
    return finalized
