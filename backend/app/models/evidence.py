import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.base import CreatedAtMixin, TimestampMixin, UUIDPKMixin


class EvidenceItem(Base, UUIDPKMixin, CreatedAtMixin):
    __tablename__ = "evidence_items"
    __table_args__ = (
        CheckConstraint(
            "supports_or_contradicts IN ('supports', 'contradicts', 'neutral')",
            name="ck_evidence_supports_or_contradicts",
        ),
    )

    venture_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ventures.id"), nullable=False, index=True
    )
    # No FK yet: the source may be a document_chunk or a future external_sources
    # record (not part of this 13-table migration) — see plan notes.
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    evidence_type: Mapped[str] = mapped_column(String, nullable=False)
    extracted_statement: Mapped[str] = mapped_column(Text, nullable=False)
    source_excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(String, nullable=True)
    publication_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reliability_grade: Mapped[str | None] = mapped_column(String, nullable=True)
    supports_or_contradicts: Mapped[str] = mapped_column(String, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Numeric(3, 2), nullable=True)
    classification: Mapped[str] = mapped_column(String, nullable=False, server_default="confidential")


# --- EEAIM v2.0 evidence ledger (SRS E01) -------------------------------------
# EvidenceItem above is the original, unused table. New code uses
# EvidenceRecord. Migration b8e3f1a6c925 adds a trigger that rejects any change
# to origin/venture/organization, so origin is fixed in the database itself.

ORIGINS = (
    "ai_assumption",
    "synthetic_dialogue",
    "secondary_source",
    "direct_interview",
    "survey",
    "observed_behavior",
    "transaction",
    "operational_measurement",
    "student_estimate",
    "ai_derived",
)
REVIEW_STATES = ("unreviewed", "reviewed", "rejected", "withdrawn")
POLARITIES = ("supports", "contradicts", "contextualizes")


class EvidenceRecord(Base, UUIDPKMixin, TimestampMixin):
    __tablename__ = "evidence_records"
    __table_args__ = (UniqueConstraint("id", "venture_id", name="uq_evidence_record_id_venture"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True
    )
    venture_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ventures.id"), nullable=False, index=True
    )
    origin: Mapped[str] = mapped_column(String(32), nullable=False)
    review_state: Mapped[str] = mapped_column(String(16), nullable=False, server_default="unreviewed")
    statement: Mapped[str] = mapped_column(Text, nullable=False)
    source_title: Mapped[str | None] = mapped_column(String(300), nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(200), nullable=True)
    excerpt: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    accessed_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    observed_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    geography: Mapped[str | None] = mapped_column(String(200), nullable=True)
    method: Mapped[str | None] = mapped_column(String(300), nullable=True)
    sample_size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    derived_from_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("evidence_records.id"), nullable=True
    )
    persona_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    # The pseudonymous respondent and consent an interview rests on (E03).
    # FKs (same venture; consent of that respondent) are in migration c2d9e6f1a734.
    respondent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    consent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    row_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")


class EvidenceLink(Base, UUIDPKMixin, CreatedAtMixin):
    """Evidence -> one exact hypothesis version. Append-only (trigger)."""

    __tablename__ = "evidence_links"
    __table_args__ = (
        UniqueConstraint("evidence_id", "hypothesis_version_id", name="uq_evidence_link"),
        ForeignKeyConstraint(
            ["evidence_id", "venture_id"],
            ["evidence_records.id", "evidence_records.venture_id"],
            name="fk_evidence_link_evidence_same_venture",
        ),
        ForeignKeyConstraint(
            ["hypothesis_version_id", "venture_id"],
            ["hypothesis_versions.id", "hypothesis_versions.venture_id"],
            name="fk_evidence_link_version_same_venture",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=False, index=True
    )
    venture_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ventures.id"), nullable=False, index=True
    )
    evidence_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    hypothesis_version_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    polarity: Mapped[str] = mapped_column(String(16), nullable=False)
    rationale: Mapped[str] = mapped_column(String(1000), nullable=False, server_default="")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
