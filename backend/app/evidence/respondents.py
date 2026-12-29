"""Pseudonymous respondents and consent (EEAIM v2.0 SRS E03, S03-02, S07-02).

Deterministic rules:
- An interview can only be marked reviewed -- and so only ever count as
  validation -- when it names an eligible respondent and an active consent.
- Withdrawing a consent withdraws every evidence record that rests on it and
  sends verdicts that relied on them to stale (AT-09).
- Making a respondent ineligible rejects their reviewed evidence: it stays on
  record as context but no longer counts (S03-02).

Respondents carry no names or contact details (privacy approval pending).
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.evidence import ledger
from app.models import Consent, EvidenceRecord, Hypothesis, Respondent

# Origins whose review needs a consented, eligible respondent.
NEEDS_RESPONDENT = frozenset({"direct_interview"})


async def review_problems(session: AsyncSession, record: EvidenceRecord) -> list[str]:
    """Why this record can't be marked reviewed yet; empty when it can."""
    if record.origin not in NEEDS_RESPONDENT:
        return []
    if record.respondent_id is None:
        return ["interview_needs_respondent"]
    problems: list[str] = []
    respondent = await session.get(Respondent, record.respondent_id)
    if respondent is None or respondent.eligibility != "eligible":
        problems.append("respondent_not_eligible")
    consent = await session.get(Consent, record.consent_id) if record.consent_id else None
    if consent is None or consent.withdrawn_at is not None:
        problems.append("interview_needs_active_consent")
    return problems


async def withdraw_consent(session: AsyncSession, consent: Consent, note: str | None) -> tuple[list[EvidenceRecord], list[Hypothesis]]:
    """Records the withdrawal and cascades it. Returns the evidence withdrawn
    and the hypotheses that went stale."""
    consent.withdrawn_at = datetime.now(UTC)
    consent.withdrawal_note = note
    records = list(
        (await session.execute(select(EvidenceRecord).where(EvidenceRecord.consent_id == consent.id))).scalars()
    )
    withdrawn: list[EvidenceRecord] = []
    staled: list[Hypothesis] = []
    for record in records:
        if record.review_state == "withdrawn":
            continue
        record.review_state = "withdrawn"
        record.review_note = "Consent withdrawn"
        record.row_version += 1
        withdrawn.append(record)
        staled += await ledger.mark_unsupported_stale(session, record)
    return withdrawn, staled


async def mark_ineligible(session: AsyncSession, respondent: Respondent) -> tuple[list[EvidenceRecord], list[Hypothesis]]:
    """Rejects the respondent's reviewed evidence (kept as context)."""
    records = list(
        (
            await session.execute(
                select(EvidenceRecord).where(
                    EvidenceRecord.respondent_id == respondent.id, EvidenceRecord.review_state == "reviewed"
                )
            )
        ).scalars()
    )
    staled: list[Hypothesis] = []
    for record in records:
        record.review_state = "rejected"
        record.review_note = "Respondent ineligible"
        record.row_version += 1
        staled += await ledger.mark_unsupported_stale(session, record)
    return records, staled
