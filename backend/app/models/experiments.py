"""EEAIM v2.0 experiment registry (SRS E08) and versioned DFV rubric (E07).
Tables from migration d4f7a2c9e815. Versions, observations and assessments
are append-only (triggers reject UPDATE).
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, ForeignKeyConstraint, Integer, Numeric, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import CreatedAtMixin, TimestampMixin, UUIDPKMixin


def _org() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True)


def _venture() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("ventures.id"), nullable=False, index=True)


def _user() -> Mapped[uuid.UUID | None]:
    return mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class Experiment(Base, UUIDPKMixin, TimestampMixin):
    __tablename__ = "experiments"
    __table_args__ = (
        UniqueConstraint("venture_id", "number", name="uq_experiment_venture_number"),
        UniqueConstraint("venture_id", "key", name="uq_experiment_venture_key"),
        UniqueConstraint("id", "venture_id", name="uq_experiment_id_venture"),
        ForeignKeyConstraint(
            ["hypothesis_id", "venture_id"], ["hypotheses.id", "hypotheses.venture_id"],
            name="fk_experiment_hypothesis_same_venture",
        ),
    )

    organization_id: Mapped[uuid.UUID] = _org()
    venture_id: Mapped[uuid.UUID] = _venture()
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    key: Mapped[str] = mapped_column(String(16), nullable=False)
    hypothesis_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    state: Mapped[str] = mapped_column(String(12), nullable=False, server_default="draft")
    current_version_no: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    source: Mapped[str] = mapped_column(String(10), nullable=False, server_default="founder")
    source_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    registered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[uuid.UUID | None] = _user()


class ExperimentVersion(Base, UUIDPKMixin, CreatedAtMixin):
    __tablename__ = "experiment_versions"
    __table_args__ = (
        UniqueConstraint("experiment_id", "version_no", name="uq_experiment_version_no"),
        UniqueConstraint("id", "venture_id", name="uq_experiment_version_id_venture"),
        ForeignKeyConstraint(
            ["experiment_id", "venture_id"], ["experiments.id", "experiments.venture_id"],
            name="fk_experiment_version_same_venture",
        ),
    )

    organization_id: Mapped[uuid.UUID] = _org()
    venture_id: Mapped[uuid.UUID] = _venture()
    experiment_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    assumption_tested: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    method_type: Mapped[str] = mapped_column(String(20), nullable=False, server_default="other")
    method: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    participants: Mapped[str] = mapped_column(String(500), nullable=False, server_default="")
    sample_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    metric: Mapped[str] = mapped_column(String(300), nullable=False, server_default="")
    unit: Mapped[str] = mapped_column(String(50), nullable=False, server_default="")
    comparator: Mapped[str] = mapped_column(String(10), nullable=False, server_default="at_least")
    pass_threshold: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    fail_threshold: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    critical: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    duration_weeks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    budget: Mapped[str] = mapped_column(String(200), nullable=False, server_default="")
    stop_rule: Mapped[str] = mapped_column(String(500), nullable=False, server_default="")
    amendment_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[uuid.UUID | None] = _user()


class ExperimentObservation(Base, UUIDPKMixin, CreatedAtMixin):
    __tablename__ = "experiment_observations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["experiment_version_id", "venture_id"], ["experiment_versions.id", "experiment_versions.venture_id"],
            name="fk_observation_version_same_venture",
        ),
        ForeignKeyConstraint(
            ["evidence_id", "venture_id"], ["evidence_records.id", "evidence_records.venture_id"],
            name="fk_observation_evidence_same_venture",
        ),
    )

    organization_id: Mapped[uuid.UUID] = _org()
    venture_id: Mapped[uuid.UUID] = _venture()
    experiment_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    evidence_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    value: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    sample_n: Mapped[int] = mapped_column(Integer, nullable=False)
    notes: Mapped[str] = mapped_column(String(2000), nullable=False, server_default="")
    recorded_by: Mapped[uuid.UUID | None] = _user()


class DfvRubricVersion(Base, UUIDPKMixin, CreatedAtMixin):
    __tablename__ = "dfv_rubric_versions"

    key: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    definition: Mapped[dict] = mapped_column(JSONB, nullable=False)


class DfvAssessment(Base, UUIDPKMixin):
    __tablename__ = "dfv_assessments"

    organization_id: Mapped[uuid.UUID] = _org()
    venture_id: Mapped[uuid.UUID] = _venture()
    rubric_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dfv_rubric_versions.id"), nullable=False
    )
    dimension: Mapped[str] = mapped_column(String(16), nullable=False)
    criterion: Mapped[str] = mapped_column(String(40), nullable=False)
    rating: Mapped[str] = mapped_column(String(10), nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    evidence_ids: Mapped[list[uuid.UUID]] = mapped_column(ARRAY(UUID(as_uuid=True)), nullable=False, default=list)
    assessor_kind: Mapped[str] = mapped_column(String(8), nullable=False)
    assessor_user_id: Mapped[uuid.UUID | None] = _user()
    reason: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
