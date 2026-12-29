"""Preregistered experiments (EEAIM v2.0 SRS E08, S12-01/02).

Deterministic rules:
- draft -> registered -> running -> completed | cancelled (cancel from any
  open state). Registering needs a metric, a pass threshold, a sample size
  and a stop rule. After registration a protocol is never edited in place:
  amending adds a new version with a reason, and the original stays.
- The outcome (rule OUTCOME_RULE_VERSION) comes from the latest observation
  on the current version whose evidence *qualifies* (reviewed, real origin).
  Observations backed by synthetic, AI or unreviewed evidence are stored but
  never count. Too small a sample is inconclusive, never a pass. The
  comparison itself reuses app/wizard/validation_plan.py:evaluate.
- Only this registry feeds gate G4 and Stage 15 -- the older Stage 12
  typed-in results are shown as unverified and never imported as outcomes.
"""

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.evidence import ledger
from app.models import EvidenceRecord, Experiment, ExperimentObservation, ExperimentVersion, Venture
from app.wizard.validation_plan import OUTCOMES, evaluate

OUTCOME_RULE_VERSION = "2027.1"
OPEN_STATES = ("draft", "registered", "running")
TRANSITIONS: dict[str, set[str]] = {
    "draft": {"registered", "cancelled"},
    "registered": {"running", "cancelled"},
    "running": {"completed", "cancelled"},
    "completed": set(),
    "cancelled": set(),
}
# Protocol fields copied from a Stage 12 AI experiment (never its results).
PLAN_FIELDS = (
    "assumption_tested", "method_type", "method", "participants", "sample_size", "metric", "unit",
    "comparator", "pass_threshold", "fail_threshold", "critical", "duration_weeks",
)


def registration_gaps(version: ExperimentVersion) -> list[str]:
    gaps = []
    if not (version.metric or "").strip():
        gaps.append("metric")
    if version.pass_threshold is None:
        gaps.append("pass_threshold")
    if not version.sample_size:
        gaps.append("sample_size")
    if not (version.stop_rule or "").strip():
        gaps.append("stop_rule")
    return gaps


def outcome(version: ExperimentVersion, observations: list[tuple[ExperimentObservation, EvidenceRecord]]) -> dict:
    """{"outcome", "reason", "observation_id"} for one experiment version."""
    counted = [(o, e) for o, e in observations if o.experiment_version_id == version.id and ledger.qualifies(e)]
    if not counted:
        ignored = any(o.experiment_version_id == version.id for o, _ in observations)
        return {"outcome": "not_run", "reason": "no_qualifying_observation" if ignored else "no_observation",
                "observation_id": None}
    latest, _ = max(counted, key=lambda pair: (pair[0].created_at, str(pair[0].id)))
    if version.sample_size and latest.sample_n < version.sample_size:
        return {"outcome": "inconclusive", "reason": "insufficient_sample", "observation_id": str(latest.id)}
    plan = {
        "comparator": version.comparator,
        "pass_threshold": float(version.pass_threshold),
        "fail_threshold": float(version.fail_threshold) if version.fail_threshold is not None else None,
    }
    return {"outcome": evaluate(plan, float(latest.value)), "reason": None, "observation_id": str(latest.id)}


def transition_problems(experiment: Experiment, target: str, version: ExperimentVersion, result: dict) -> list[str]:
    if target not in TRANSITIONS.get(experiment.state, set()):
        return [f"transition_not_allowed:{experiment.state}->{target}"]
    if target == "registered":
        return [f"missing:{gap}" for gap in registration_gaps(version)]
    if target == "completed" and result["outcome"] == "not_run":
        return ["no_qualifying_observation"]
    return []


async def load_registry(session: AsyncSession, venture: Venture) -> list[dict]:
    """Every experiment with its current version and computed outcome."""
    rows = (
        await session.execute(
            select(Experiment, ExperimentVersion)
            .join(ExperimentVersion, ExperimentVersion.experiment_id == Experiment.id)
            .where(Experiment.venture_id == venture.id, ExperimentVersion.version_no == Experiment.current_version_no)
            .order_by(Experiment.number)
        )
    ).all()
    version_ids = [v.id for _, v in rows]
    observations = (
        [
            (o, e)
            for o, e in (
                await session.execute(
                    select(ExperimentObservation, EvidenceRecord)
                    .join(EvidenceRecord, EvidenceRecord.id == ExperimentObservation.evidence_id)
                    .where(ExperimentObservation.experiment_version_id.in_(version_ids))
                )
            ).all()
        ]
        if version_ids
        else []
    )
    return [
        {"experiment": e, "version": v, "result": outcome(v, observations)}
        for e, v in rows
    ]


def summarize_registry(registry: list[dict]) -> dict:
    """Counts by outcome for registered (not draft, not cancelled) experiments,
    plus the critical ones -- the shape Stage 15 and gate G4 use."""
    active = [r for r in registry if r["experiment"].state in ("registered", "running", "completed")]
    counts = {name: 0 for name in OUTCOMES}
    for r in active:
        counts[r["result"]["outcome"]] += 1
    critical = [
        {"id": str(r["experiment"].id), "key": r["experiment"].key, "title": r["experiment"].title,
         "outcome": r["result"]["outcome"], "state": r["experiment"].state}
        for r in active
        if r["version"].critical
    ]
    return {
        "rule_version": OUTCOME_RULE_VERSION,
        "total": len(active),
        "drafts": sum(1 for r in registry if r["experiment"].state == "draft"),
        "counts": counts,
        "critical": critical,
    }


def decimal_or_none(value) -> Decimal | None:
    return None if value is None else Decimal(str(value))
