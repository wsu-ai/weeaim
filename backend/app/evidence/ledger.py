"""Evidence ledger and hypothesis registry rules (EEAIM v2.0 SRS E01/E02).

Deterministic application code -- never model output -- decides what counts
as evidence, which hypothesis states are allowed and how the backlog is
ranked (CLAUDE.md). The rules:

- An evidence record's origin is fixed at creation (also enforced by a
  database trigger). Clients may only record human-gathered origins;
  synthetic dialogue and AI assumptions/derivations are set by server code.
- Only *reviewed* evidence of a *real* origin (interview, survey, observed
  behavior, transaction, operational measurement) qualifies. Synthetic, AI,
  secondary and estimated records can inform but never validate a claim.
- "supported" needs at least one qualifying supporting link on the current
  version; "contradicted" needs a qualifying contradicting link.
  Contradicting links are always listed -- nothing hides them.
- A hypothesis can only be registered (ready_to_test) once it has a metric,
  a threshold and a falsification condition.
- Revising a hypothesis adds a version and sends it back to draft; earlier
  versions and their links are kept.
"""

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import EvidenceLink, EvidenceRecord, Hypothesis, HypothesisVersion

# Human-gathered origins a client may choose.
CLIENT_ORIGINS = (
    "direct_interview",
    "survey",
    "observed_behavior",
    "transaction",
    "operational_measurement",
    "secondary_source",
    "student_estimate",
)
# Origins that only server code paths assign.
SERVER_ORIGINS = ("synthetic_dialogue", "ai_assumption", "ai_derived")
# Real, primary evidence: the only kinds that can validate a claim.
QUALIFYING_ORIGINS = frozenset(
    {"direct_interview", "survey", "observed_behavior", "transaction", "operational_measurement"}
)
# How the UI groups origins on badges.
ORIGIN_GROUP = {
    "synthetic_dialogue": "synthetic",
    "ai_assumption": "ai",
    "ai_derived": "ai",
    "secondary_source": "secondary",
    "student_estimate": "estimate",
    **{origin: "real" for origin in QUALIFYING_ORIGINS},
}

TRANSITIONS: dict[str, set[str]] = {
    "draft": {"ready_to_test"},
    "ready_to_test": {"testing", "draft"},
    "testing": {"supported", "contradicted", "inconclusive", "ready_to_test"},
    "supported": {"testing"},
    "contradicted": {"testing"},
    "inconclusive": {"testing"},
    "stale": {"testing", "ready_to_test"},
}
UNTESTED_STATES = {"draft", "ready_to_test", "testing", "inconclusive", "stale"}
BACKLOG_BASIS = "impact x uncertainty (1-25), untested hypotheses first"


def qualifies(record: EvidenceRecord) -> bool:
    return record.review_state == "reviewed" and record.origin in QUALIFYING_ORIGINS


def registration_gaps(version: HypothesisVersion) -> list[str]:
    """Fields a hypothesis still needs before it can be tested (S02-01)."""
    return [
        field
        for field in ("metric", "threshold", "falsification_condition")
        if not (getattr(version, field) or "").strip()
    ]


def transition_problems(
    current: str, target: str, version: HypothesisVersion, links: list[tuple[EvidenceLink, EvidenceRecord]]
) -> list[str]:
    """Why current -> target is not allowed; empty when it is."""
    if target not in TRANSITIONS.get(current, set()):
        return [f"transition_not_allowed:{current}->{target}"]
    problems: list[str] = []
    if target == "ready_to_test":
        problems += [f"missing:{field}" for field in registration_gaps(version)]
    if target == "supported" and not any(l.polarity == "supports" and qualifies(e) for l, e in links):
        problems.append("no_qualifying_supporting_evidence")
    if target == "contradicted" and not any(l.polarity == "contradicts" and qualifies(e) for l, e in links):
        problems.append("no_qualifying_contradicting_evidence")
    return problems


def risk_score(version: HypothesisVersion) -> int:
    return version.impact * version.uncertainty


def rank_backlog(items: Iterable[tuple[Hypothesis, HypothesisVersion]]) -> list[tuple[Hypothesis, HypothesisVersion]]:
    """Untested first, then highest impact x uncertainty, then oldest (E02-02)."""
    return sorted(
        items,
        key=lambda pair: (pair[0].state not in UNTESTED_STATES, -risk_score(pair[1]), pair[0].number),
    )


async def current_version(session: AsyncSession, hypothesis: Hypothesis) -> HypothesisVersion:
    return (
        await session.execute(
            select(HypothesisVersion).where(
                HypothesisVersion.hypothesis_id == hypothesis.id,
                HypothesisVersion.version_no == hypothesis.current_version_no,
            )
        )
    ).scalar_one()


async def links_for_versions(
    session: AsyncSession, version_ids: list
) -> list[tuple[EvidenceLink, EvidenceRecord]]:
    if not version_ids:
        return []
    rows = await session.execute(
        select(EvidenceLink, EvidenceRecord)
        .join(EvidenceRecord, EvidenceRecord.id == EvidenceLink.evidence_id)
        .where(EvidenceLink.hypothesis_version_id.in_(version_ids))
        .order_by(EvidenceLink.created_at, EvidenceLink.id)
    )
    return [(link, record) for link, record in rows.all()]


async def mark_unsupported_stale(session: AsyncSession, evidence: EvidenceRecord) -> list[Hypothesis]:
    """After evidence stops qualifying (withdrawn or rejected), any hypothesis
    whose supported/contradicted verdict rested on it -- and no longer has
    other qualifying evidence for that verdict -- becomes stale."""
    rows = await session.execute(
        select(Hypothesis, HypothesisVersion)
        .join(HypothesisVersion, HypothesisVersion.hypothesis_id == Hypothesis.id)
        .join(EvidenceLink, EvidenceLink.hypothesis_version_id == HypothesisVersion.id)
        .where(
            EvidenceLink.evidence_id == evidence.id,
            HypothesisVersion.version_no == Hypothesis.current_version_no,
            Hypothesis.state.in_(("supported", "contradicted")),
        )
    )
    staled: list[Hypothesis] = []
    for hypothesis, version in rows.all():
        polarity = "supports" if hypothesis.state == "supported" else "contradicts"
        links = await links_for_versions(session, [version.id])
        if not any(link.polarity == polarity and qualifies(record) for link, record in links):
            hypothesis.state = "stale"
            staled.append(hypothesis)
    return staled
