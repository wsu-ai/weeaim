"""Versioned, evidence-linked DFV rubric (EEAIM v2.0 SRS E07, S09-01/02/03).

Deterministic scoring (CLAUDE.md): a criterion's current rating is its
latest assessment row (AI or human); earlier rows are kept as history.

    points            strong 100 / moderate 60 / weak 20; unknown excluded
    dimension score   weighted mean of its *known* criteria (None if none)
    overall score     mean of the dimension scores that exist
    coverage          criteria backed by >= 1 qualifying evidence / all criteria

A score is a rubric score, never a probability of success. Coverage is
reported separately: a "strong" rating with no real evidence behind it --
such as the AI's -- stays "unsupported" (S09-02).
"""

from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.evidence import ledger
from app.models import DfvAssessment, DfvRubricVersion, EvidenceRecord, Venture

CURRENT_RUBRIC_KEY = "dfv-2027.1"


def criteria_of(definition: dict) -> list[tuple[str, str]]:
    return [(dimension, criterion) for dimension, names in definition["dimensions"].items() for criterion in names]


def _whole(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def score(definition: dict, current: dict[str, DfvAssessment], evidence: dict) -> dict:
    """Scores, coverage and per-criterion status from the current ratings.
    evidence maps evidence id -> EvidenceRecord for this venture."""
    points = definition["points"]
    weights = definition.get("weights") or {}
    criteria = []
    for dimension, criterion in criteria_of(definition):
        row = current.get(criterion)
        rating = row.rating if row else "unknown"
        linked = [evidence[i] for i in (row.evidence_ids if row else []) if i in evidence]
        qualifying = [e for e in linked if ledger.qualifies(e)]
        lost = [e for e in linked if e.review_state in ("withdrawn", "rejected")]
        if rating == "unknown":
            status = "unknown"
        elif qualifying:
            status = "supported"
        elif lost:
            status = "stale"
        else:
            status = "unsupported"
        criteria.append({
            "dimension": dimension,
            "criterion": criterion,
            "rating": rating,
            "status": status,
            "weight": weights.get(criterion, 1),
            "assessor_kind": row.assessor_kind if row else None,
            "rationale": row.rationale if row else "",
            "reason": row.reason if row else None,
            "evidence_ids": [str(i) for i in (row.evidence_ids if row else [])],
            "qualifying_evidence": len(qualifying),
            "assessed_at": row.created_at.isoformat() if row else None,
        })

    dimensions: dict[str, int | None] = {}
    for dimension in definition["dimensions"]:
        known = [c for c in criteria if c["dimension"] == dimension and c["rating"] != "unknown"]
        total_weight = sum((Decimal(str(c["weight"])) for c in known), Decimal(0))
        if not known or total_weight == 0:
            dimensions[dimension] = None
            continue
        weighted = sum((Decimal(points[c["rating"]]) * Decimal(str(c["weight"])) for c in known), Decimal(0))
        dimensions[dimension] = _whole(weighted / total_weight)
    present = [v for v in dimensions.values() if v is not None]
    overall = _whole(Decimal(sum(present)) / len(present)) if present else None
    supported = sum(1 for c in criteria if c["status"] == "supported")
    return {
        "kind": "rubric_score",  # not a probability of success
        "dimensions": dimensions,
        "overall": overall,
        "coverage": {"supported": supported, "total": len(criteria),
                     "ratio": float(Decimal(supported) / len(criteria)) if criteria else 0.0},
        "unknown": sum(1 for c in criteria if c["status"] == "unknown"),
        "unsupported": sum(1 for c in criteria if c["status"] in ("unsupported", "stale")),
        "criteria": criteria,
    }


async def current_rubric(session: AsyncSession) -> DfvRubricVersion:
    return (
        await session.execute(select(DfvRubricVersion).where(DfvRubricVersion.key == CURRENT_RUBRIC_KEY))
    ).scalar_one()


async def evaluate_venture(session: AsyncSession, venture: Venture) -> dict:
    """The rubric result for a venture, plus the full assessment history."""
    rubric = await current_rubric(session)
    rows = list(
        (
            await session.execute(
                select(DfvAssessment)
                .where(DfvAssessment.venture_id == venture.id, DfvAssessment.rubric_version_id == rubric.id)
                .order_by(DfvAssessment.created_at, DfvAssessment.id)
            )
        ).scalars()
    )
    current: dict[str, DfvAssessment] = {}
    for row in rows:
        current[row.criterion] = row  # ordered oldest first, so the latest wins
    evidence = {
        e.id: e
        for e in (
            await session.execute(select(EvidenceRecord).where(EvidenceRecord.venture_id == venture.id))
        ).scalars()
    }
    result = score(rubric.definition, current, evidence)
    return {
        "rubric": {"key": rubric.key, **rubric.definition},
        **result,
        "assessed": bool(rows),
        "history": [
            {"id": str(r.id), "criterion": r.criterion, "rating": r.rating, "assessor_kind": r.assessor_kind,
             "reason": r.reason, "rationale": r.rationale, "evidence_ids": [str(i) for i in r.evidence_ids],
             "created_at": r.created_at.isoformat()}
            for r in reversed(rows)
        ],
    }
