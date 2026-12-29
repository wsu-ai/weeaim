"""Evidence gates G1-G6 (EEAIM v2.0 SRS section 3, E04-01).

A versioned, deterministic rules engine: stage completion never implies
validation. Each gate is "passed", "not_ready" (with the predicates that
failed) or "blocked" (a mandatory safety block that nothing overrides).
Gates read only reviewed, real-origin evidence (ledger.qualifies) -- a fully
completed venture built on synthetic or AI evidence passes none of them.

Faculty review and exploration exceptions need cohorts and faculty roles,
which aren't built yet: results say faculty_review "not_configured" rather
than pretending a review happened.
"""

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.evidence import experiments as experiment_rules
from app.evidence import ledger
from app.models import EvidenceLink, EvidenceRecord, Hypothesis, HypothesisVersion, Risk, Venture, WizardResponse

GATE_POLICY_VERSION = "2027.1"
# Origins that can show demand or willingness to pay (G2). Operational
# measurements are real but don't speak to demand; synthetic, AI, secondary
# and estimated records never count.
DEMAND_ORIGINS = frozenset({"transaction", "observed_behavior", "survey", "direct_interview"})
BLOCKING_STATUSES = ("open", "accepted")

GATES = (
    ("G1", "problem_segment", ("problem_definition", "customer_definition")),
    ("G2", "demand", ("value_proposition", "market_evidence", "persona_validation", "competitive_position", "dfv_assessment")),
    ("G3", "mvp_safety", ("mvp",)),
    ("G4", "model_experiments", ("business_model", "validation_plan")),
    ("G5", "financial_market", ("financial_analysis", "marketing_plan")),
    ("G6", "decision", ("decision_roadmap",)),
)


@dataclass
class GateContext:
    responses: dict[str, WizardResponse]
    pairs: list[tuple[Hypothesis, HypothesisVersion]]
    links: list[tuple[EvidenceLink, EvidenceRecord]]
    risks: list[Risk]
    # The experiment registry (app/evidence/experiments.py:load_registry).
    registry: list = field(default_factory=list)
    links_by_version: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        for link, record in self.links:
            self.links_by_version.setdefault(link.hypothesis_version_id, []).append((link, record))


def blocking_risks(risks: list[Risk]) -> list[Risk]:
    """Critical residual risks that are still open or merely accepted."""
    return [r for r in risks if r.residual_severity == "critical" and r.status in BLOCKING_STATUSES]


def _answers(ctx: GateContext, slug: str) -> dict:
    r = ctx.responses.get(slug)
    return r.answers if r is not None and isinstance(r.answers, dict) else {}


def _analysis(ctx: GateContext, slug: str) -> dict:
    r = ctx.responses.get(slug)
    return r.ai_analysis if r is not None and isinstance(r.ai_analysis, dict) else {}


def _supported_with(ctx: GateContext, stage: str, origins: frozenset | None = None) -> list[str]:
    """IDs of qualifying supporting evidence on supported hypotheses of a stage."""
    ids: list[str] = []
    for hypothesis, version in ctx.pairs:
        if hypothesis.stage_slug != stage or hypothesis.state != "supported":
            continue
        for link, record in ctx.links_by_version.get(version.id, []):
            if link.polarity == "supports" and ledger.qualifies(record) and (origins is None or record.origin in origins):
                ids.append(str(record.id))
    return ids


def _result(gate_id: str, key: str, stages: tuple, failed: list[str], blocked: bool = False, **extra) -> dict:
    state = "blocked" if blocked else ("passed" if not failed else "not_ready")
    return {"id": gate_id, "key": key, "stages": list(stages), "state": state, "failed": failed, **extra}


def evaluate_gates(ctx: GateContext) -> dict:
    results: dict[str, dict] = {}
    spec = {g: (k, s) for g, k, s in GATES}

    # G1: specific testable problem/segment claims, one backed by real evidence.
    failed = []
    registered = {
        stage: [h for h, _ in ctx.pairs if h.stage_slug == stage and h.state != "draft"]
        for stage in ("problem_definition", "customer_definition")
    }
    if not registered["problem_definition"]:
        failed.append("no_registered_problem_hypothesis")
    if not registered["customer_definition"]:
        failed.append("no_registered_customer_hypothesis")
    g1_evidence = _supported_with(ctx, "problem_definition") + _supported_with(ctx, "customer_definition")
    if not g1_evidence:
        failed.append("no_supported_problem_or_customer_claim")
    results["G1"] = _result("G1", *spec["G1"], failed, evidence_ids=g1_evidence)

    # G2: actual customer evidence for demand/value (never synthetic or secondary).
    g2_evidence = _supported_with(ctx, "value_proposition", DEMAND_ORIGINS)
    results["G2"] = _result(
        "G2", *spec["G2"], [] if g2_evidence else ["no_real_demand_evidence"], evidence_ids=g2_evidence
    )

    # G3: bounded MVP scope and test, and no unresolved critical risk.
    mvp = _answers(ctx, "mvp")
    failed = []
    if not str(mvp.get("build_plan") or "").strip():
        failed.append("no_mvp_build_plan")
    if not str(mvp.get("test_plan") or "").strip():
        failed.append("no_mvp_test_plan")
    blockers = blocking_risks(ctx.risks)
    if blockers:
        failed.append("critical_risk_unresolved")
    results["G3"] = _result(
        "G3", *spec["G3"], failed, blocked=bool(blockers), risk_ids=[str(r.id) for r in blockers]
    )

    # G4: registered tests with outcomes from real evidence, no failed
    # critical test, contradictions reviewed. Only the experiment registry
    # counts -- never results typed into the Stage 12 plan (SRS E08).
    summary = experiment_rules.summarize_registry(ctx.registry)
    critical = [c["outcome"] for c in summary["critical"]]
    failed = []
    if not summary["total"]:
        failed.append("no_registered_experiments")
    elif not critical:
        failed.append("no_critical_experiment")
    elif any(o == "not_run" for o in critical):
        failed.append("critical_experiments_not_run")
    if "failed" in critical:
        failed.append("critical_experiment_failed")
    contradicted = [
        h.stable_key
        for h, v in ctx.pairs
        if h.state == "supported"
        and any(l.polarity == "contradicts" and ledger.qualifies(r) for l, r in ctx.links_by_version.get(v.id, []))
    ]
    if contradicted:
        failed.append("unresolved_contradictions")
    results["G4"] = _result("G4", *spec["G4"], failed, hypotheses=contradicted)

    # G5: projection with seed covered, marketing budget reconciled.
    projection = _answers(ctx, "financial_analysis").get("projection")
    failed = []
    if not isinstance(projection, dict):
        failed.append("no_projection")
    else:
        m = projection.get("metrics") or {}
        if (m.get("seed_required") or 0) > 0 and not m.get("seed_covered_by_planned_raise"):
            failed.append("seed_not_covered")
    budget = _analysis(ctx, "marketing_plan").get("budget")
    if not isinstance(budget, dict):
        failed.append("no_marketing_plan")
    elif budget.get("over_projection"):
        failed.append("marketing_budget_over_projection")
    results["G5"] = _result("G5", *spec["G5"], failed)

    # G6: every earlier gate passed and a decision submitted.
    failed = [f"gate_not_passed:{g}" for g in ("G1", "G2", "G3", "G4", "G5") if results[g]["state"] != "passed"]
    if not _answers(ctx, "decision_roadmap").get("dossier_hash"):
        failed.append("no_submitted_decision")
    results["G6"] = _result("G6", *spec["G6"], failed)

    return {
        "policy_version": GATE_POLICY_VERSION,
        "faculty_review": "not_configured",
        "gates": [results[g] for g, _, _ in GATES],
    }


async def load_context(session: AsyncSession, venture: Venture, responses: dict[str, WizardResponse]) -> GateContext:
    pairs = [
        (h, v)
        for h, v in (
            await session.execute(
                select(Hypothesis, HypothesisVersion)
                .join(HypothesisVersion, HypothesisVersion.hypothesis_id == Hypothesis.id)
                .where(Hypothesis.venture_id == venture.id, HypothesisVersion.version_no == Hypothesis.current_version_no)
                .order_by(Hypothesis.number)
            )
        ).all()
    ]
    links = await ledger.links_for_versions(session, [v.id for _, v in pairs])
    risks = list((await session.execute(select(Risk).where(Risk.venture_id == venture.id))).scalars())
    registry = await experiment_rules.load_registry(session, venture)
    return GateContext(responses=responses, pairs=pairs, links=links, risks=risks, registry=registry)
