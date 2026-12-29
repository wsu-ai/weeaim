"""EEAIM v2.0 hypothesis registry (SRS E02).

A Hypothesis is the stable record (key H-001, state); each revision of its
claim is a new HypothesisVersion row. Versions are never updated -- a
trigger in migration b8e3f1a6c925 rejects UPDATE -- so evidence links
always point at the exact wording they were judged against.
"""

import uuid

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Integer, SmallInteger, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import CreatedAtMixin, TimestampMixin, UUIDPKMixin

HYPOTHESIS_STATES = ("draft", "ready_to_test", "testing", "supported", "contradicted", "inconclusive", "stale")
MATERIALITY = ("low", "medium", "high")


class Hypothesis(Base, UUIDPKMixin, TimestampMixin):
    __tablename__ = "hypotheses"
    __table_args__ = (
        UniqueConstraint("venture_id", "number", name="uq_hypothesis_venture_number"),
        UniqueConstraint("venture_id", "stable_key", name="uq_hypothesis_venture_key"),
        UniqueConstraint("id", "venture_id", name="uq_hypothesis_id_venture"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True
    )
    venture_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ventures.id"), nullable=False, index=True
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    stable_key: Mapped[str] = mapped_column(String(16), nullable=False)
    stage_slug: Mapped[str | None] = mapped_column(String(40), nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False, server_default="draft")
    current_version_no: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class HypothesisVersion(Base, UUIDPKMixin, CreatedAtMixin):
    __tablename__ = "hypothesis_versions"
    __table_args__ = (
        UniqueConstraint("hypothesis_id", "version_no", name="uq_hypothesis_version_no"),
        UniqueConstraint("id", "venture_id", name="uq_hypothesis_version_id_venture"),
        ForeignKeyConstraint(
            ["hypothesis_id", "venture_id"],
            ["hypotheses.id", "hypotheses.venture_id"],
            name="fk_hypothesis_version_same_venture",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True
    )
    venture_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ventures.id"), nullable=False, index=True
    )
    hypothesis_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    claim: Mapped[str] = mapped_column(Text, nullable=False)
    segment: Mapped[str] = mapped_column(String(300), nullable=False, server_default="")
    metric: Mapped[str] = mapped_column(String(300), nullable=False, server_default="")
    threshold: Mapped[str] = mapped_column(String(300), nullable=False, server_default="")
    falsification_condition: Mapped[str] = mapped_column(String(500), nullable=False, server_default="")
    rationale: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    materiality: Mapped[str] = mapped_column(String(8), nullable=False, server_default="medium")
    impact: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="3")
    uncertainty: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="3")
    revision_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
