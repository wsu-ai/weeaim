"""EEAIM v2.0 risk register (SRS E10-01) and pseudonymous respondents with
consent history (SRS E03). Tables from migration c2d9e6f1a734.

Respondents carry no names or contact details. A consent row can change in
exactly one way -- recording its withdrawal once -- enforced by a trigger.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, ForeignKeyConstraint, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import TimestampMixin, UUIDPKMixin

LENSES = ("purpose", "people", "profit", "planet", "partnerships")
RISK_CATEGORIES = ("privacy", "safety", "discrimination", "financial", "partner", "other")
SEVERITIES = ("low", "medium", "high", "critical")
RISK_STATUSES = ("open", "mitigated", "accepted", "closed")
ELIGIBILITY = ("eligible", "ineligible", "unknown")


def _org() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True)


def _venture() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("ventures.id"), nullable=False, index=True)


def _user() -> Mapped[uuid.UUID | None]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class Risk(Base, UUIDPKMixin, TimestampMixin):
    __tablename__ = "risks"

    organization_id: Mapped[uuid.UUID] = _org()
    venture_id: Mapped[uuid.UUID] = _venture()
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    stakeholder: Mapped[str] = mapped_column(String(200), nullable=False, server_default="")
    lens: Mapped[str] = mapped_column(String(16), nullable=False)
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    severity: Mapped[str] = mapped_column(String(8), nullable=False)
    residual_severity: Mapped[str] = mapped_column(String(8), nullable=False)
    mitigation: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    owner: Mapped[str] = mapped_column(String(100), nullable=False, server_default="")
    status: Mapped[str] = mapped_column(String(12), nullable=False, server_default="open")
    created_by: Mapped[uuid.UUID | None] = _user()
    updated_by: Mapped[uuid.UUID | None] = _user()
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class Respondent(Base, UUIDPKMixin, TimestampMixin):
    __tablename__ = "respondents"
    __table_args__ = (
        UniqueConstraint("venture_id", "number", name="uq_respondent_venture_number"),
        UniqueConstraint("venture_id", "code", name="uq_respondent_venture_code"),
        UniqueConstraint("id", "venture_id", name="uq_respondent_id_venture"),
    )

    organization_id: Mapped[uuid.UUID] = _org()
    venture_id: Mapped[uuid.UUID] = _venture()
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    segment: Mapped[str] = mapped_column(String(200), nullable=False, server_default="")
    recruitment_channel: Mapped[str] = mapped_column(String(200), nullable=False, server_default="")
    eligibility: Mapped[str] = mapped_column(String(12), nullable=False, server_default="unknown")
    eligibility_note: Mapped[str] = mapped_column(String(500), nullable=False, server_default="")
    created_by: Mapped[uuid.UUID | None] = _user()


class Consent(Base, UUIDPKMixin):
    __tablename__ = "consents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["respondent_id", "venture_id"],
            ["respondents.id", "respondents.venture_id"],
            name="fk_consent_respondent_same_venture",
        ),
        UniqueConstraint("id", "venture_id", name="uq_consent_id_venture"),
        UniqueConstraint("id", "respondent_id", name="uq_consent_id_respondent"),
    )

    organization_id: Mapped[uuid.UUID] = _org()
    venture_id: Mapped[uuid.UUID] = _venture()
    respondent_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    purpose: Mapped[str] = mapped_column(String(500), nullable=False)
    scope: Mapped[str] = mapped_column(String(500), nullable=False, server_default="")
    instrument_version: Mapped[str] = mapped_column(String(100), nullable=False, server_default="")
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdrawal_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    recorded_by: Mapped[uuid.UUID | None] = _user()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
