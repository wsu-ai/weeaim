"""evidence ledger, hypothesis registry and the Stage 15 question schema (EEAIM v2.0 SRS E01/E02/E09)

Revision ID: b8e3f1a6c925
Revises: d6b3f8a2c517
Create Date: 2026-12-29 10:00:00.000000

- evidence_records: typed evidence with an origin fixed at creation (a
  trigger rejects any change), separate from its review state.
- hypotheses / hypothesis_versions: versioned, falsifiable claims. Versions
  are never updated: a revision inserts a new version.
- evidence_links: evidence -> exact hypothesis version, with polarity.
  Append-only; composite foreign keys keep both ends in the same venture.

Every table carries organization_id and is tenant-isolated by RLS, like
persona_messages (a1c5e8f3b602). The legacy evidence_items table is unused
and left as is.
"""
import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'b8e3f1a6c925'
down_revision: Union[str, Sequence[str], None] = 'd6b3f8a2c517'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Same tenant condition as ed93609ca675 (see the NULLIF note there).
CURRENT_ORG = "NULLIF(current_setting('app.current_organization_id', true), '')::uuid"
CONDITION = f"organization_id = {CURRENT_ORG}"

ORIGINS = (
    "ai_assumption", "synthetic_dialogue", "secondary_source", "direct_interview", "survey",
    "observed_behavior", "transaction", "operational_measurement", "student_estimate", "ai_derived",
)
REVIEW_STATES = ("unreviewed", "reviewed", "rejected", "withdrawn")
HYPOTHESIS_STATES = (
    "draft", "ready_to_test", "testing", "supported", "contradicted", "inconclusive", "stale",
)
POLARITIES = ("supports", "contradicts", "contextualizes")
TABLES = ("evidence_links", "hypothesis_versions", "hypotheses", "evidence_records")

DECISION_QUESTION_SCHEMA = {
    "fields": [
        {
            "name": "rationale",
            "label_en": "Why is this the right decision now? Cite the evidence it rests on.",
            "label_ko": "왜 지금 이 결정이 옳은가요? 근거가 되는 증거를 함께 적어 주세요.",
            "type": "text",
        },
        {
            "name": "residual_risks",
            "label_en": "What risks and uncertainties remain after this decision?",
            "label_ko": "이 결정 이후에도 남아 있는 위험과 불확실성은 무엇인가요?",
            "type": "text",
        },
    ]
}
DECISION_OBJECTIVE = (
    "Make a human-owned decision -- proceed with a scoped pilot, validate further, pivot, hold "
    "or stop -- from the current evidence, and plan the next tests."
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _uuid(name: str, *args, **kwargs) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kwargs)


def _tenant_columns() -> list[sa.Column]:
    return [
        _uuid("id", primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _uuid("organization_id", sa.ForeignKey("organizations.id"), nullable=False),
        _uuid("venture_id", sa.ForeignKey("ventures.id"), nullable=False),
    ]


def _user_fk(name: str) -> sa.Column:
    return _uuid(name, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "evidence_records",
        *_tenant_columns(),
        sa.Column("origin", sa.String(32), nullable=False),
        sa.Column("review_state", sa.String(16), nullable=False, server_default="unreviewed"),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("source_title", sa.String(300), nullable=True),
        sa.Column("source_url", sa.String(2000), nullable=True),
        sa.Column("publisher", sa.String(200), nullable=True),
        sa.Column("excerpt", sa.Text(), nullable=True),
        sa.Column("published_at", sa.Date(), nullable=True),
        sa.Column("accessed_at", sa.Date(), nullable=True),
        sa.Column("observed_at", sa.Date(), nullable=True),
        sa.Column("geography", sa.String(200), nullable=True),
        sa.Column("method", sa.String(300), nullable=True),
        sa.Column("sample_size", sa.Integer(), nullable=True),
        _uuid("derived_from_id", sa.ForeignKey("evidence_records.id"), nullable=True),
        sa.Column("persona_id", sa.String(36), nullable=True),
        _user_fk("created_by"),
        _user_fk("reviewed_by"),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.String(1000), nullable=True),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default="1"),
        _created_at(),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(_in("origin", ORIGINS), name="ck_evidence_record_origin"),
        sa.CheckConstraint(_in("review_state", REVIEW_STATES), name="ck_evidence_record_review_state"),
        sa.CheckConstraint("char_length(statement) BETWEEN 1 AND 4000", name="ck_evidence_record_statement"),
        sa.CheckConstraint("sample_size IS NULL OR sample_size >= 0", name="ck_evidence_record_sample_size"),
        # Synthetic dialogue always names the persona it came from.
        sa.CheckConstraint(
            "origin <> 'synthetic_dialogue' OR persona_id IS NOT NULL", name="ck_evidence_record_synthetic_persona"
        ),
        sa.UniqueConstraint("id", "venture_id", name="uq_evidence_record_id_venture"),
    )

    op.create_table(
        "hypotheses",
        *_tenant_columns(),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("stable_key", sa.String(16), nullable=False),
        sa.Column("stage_slug", sa.String(40), nullable=True),
        sa.Column("state", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("current_version_no", sa.Integer(), nullable=False, server_default="1"),
        _user_fk("created_by"),
        _created_at(),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(_in("state", HYPOTHESIS_STATES), name="ck_hypothesis_state"),
        sa.UniqueConstraint("venture_id", "number", name="uq_hypothesis_venture_number"),
        sa.UniqueConstraint("venture_id", "stable_key", name="uq_hypothesis_venture_key"),
        sa.UniqueConstraint("id", "venture_id", name="uq_hypothesis_id_venture"),
    )

    op.create_table(
        "hypothesis_versions",
        *_tenant_columns(),
        _uuid("hypothesis_id", nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("claim", sa.Text(), nullable=False),
        sa.Column("segment", sa.String(300), nullable=False, server_default=""),
        sa.Column("metric", sa.String(300), nullable=False, server_default=""),
        sa.Column("threshold", sa.String(300), nullable=False, server_default=""),
        sa.Column("falsification_condition", sa.String(500), nullable=False, server_default=""),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column("materiality", sa.String(8), nullable=False, server_default="medium"),
        sa.Column("impact", sa.SmallInteger(), nullable=False, server_default="3"),
        sa.Column("uncertainty", sa.SmallInteger(), nullable=False, server_default="3"),
        sa.Column("revision_reason", sa.String(500), nullable=True),
        _user_fk("created_by"),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["hypothesis_id", "venture_id"], ["hypotheses.id", "hypotheses.venture_id"],
            name="fk_hypothesis_version_same_venture",
        ),
        sa.CheckConstraint("char_length(claim) BETWEEN 1 AND 2000", name="ck_hypothesis_version_claim"),
        sa.CheckConstraint(_in("materiality", ("low", "medium", "high")), name="ck_hypothesis_version_materiality"),
        sa.CheckConstraint("impact BETWEEN 1 AND 5", name="ck_hypothesis_version_impact"),
        sa.CheckConstraint("uncertainty BETWEEN 1 AND 5", name="ck_hypothesis_version_uncertainty"),
        sa.UniqueConstraint("hypothesis_id", "version_no", name="uq_hypothesis_version_no"),
        sa.UniqueConstraint("id", "venture_id", name="uq_hypothesis_version_id_venture"),
    )

    op.create_table(
        "evidence_links",
        *_tenant_columns(),
        _uuid("evidence_id", nullable=False),
        _uuid("hypothesis_version_id", nullable=False),
        sa.Column("polarity", sa.String(16), nullable=False),
        sa.Column("rationale", sa.String(1000), nullable=False, server_default=""),
        _user_fk("created_by"),
        _created_at(),
        sa.ForeignKeyConstraint(
            ["evidence_id", "venture_id"], ["evidence_records.id", "evidence_records.venture_id"],
            name="fk_evidence_link_evidence_same_venture",
        ),
        sa.ForeignKeyConstraint(
            ["hypothesis_version_id", "venture_id"], ["hypothesis_versions.id", "hypothesis_versions.venture_id"],
            name="fk_evidence_link_version_same_venture",
        ),
        sa.CheckConstraint(_in("polarity", POLARITIES), name="ck_evidence_link_polarity"),
        sa.UniqueConstraint("evidence_id", "hypothesis_version_id", name="uq_evidence_link"),
    )

    for table, columns in (
        ("evidence_records", ("organization_id", "venture_id")),
        ("hypotheses", ("organization_id", "venture_id")),
        ("hypothesis_versions", ("organization_id", "venture_id", "hypothesis_id")),
        ("evidence_links", ("organization_id", "venture_id", "evidence_id", "hypothesis_version_id")),
    ):
        for column in columns:
            op.create_index(f"ix_{table}_{column}", table, [column])

    # Database-level integrity, not just application checks (SRS E01-01,
    # S07-01): an evidence record's origin and owner never change; hypothesis
    # versions and evidence links are never updated. Deletion stays possible
    # only so a whole venture can be permanently deleted.
    op.execute(
        """
        CREATE FUNCTION evidence_records_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.origin IS DISTINCT FROM OLD.origin THEN
                RAISE EXCEPTION 'evidence origin is immutable' USING ERRCODE = 'check_violation';
            END IF;
            IF NEW.venture_id IS DISTINCT FROM OLD.venture_id
               OR NEW.organization_id IS DISTINCT FROM OLD.organization_id THEN
                RAISE EXCEPTION 'evidence owner is immutable' USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER evidence_records_guard BEFORE UPDATE ON evidence_records "
        "FOR EACH ROW EXECUTE FUNCTION evidence_records_guard()"
    )
    op.execute(
        """
        CREATE FUNCTION reject_update() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME USING ERRCODE = 'check_violation';
        END $$
        """
    )
    for table in ("hypothesis_versions", "evidence_links"):
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION reject_update()"
        )

    # Tenant isolation. Grants for venture_app/venture_service come from the
    # default privileges (ed93609ca675); the Supabase API roles get none
    # (a7c3e5f9d218).
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} FOR ALL USING ({CONDITION}) WITH CHECK ({CONDITION})")

    # Stage 15 becomes a real stage.
    op.get_bind().execute(
        sa.text(
            "UPDATE wizard_stages SET question_schema = CAST(:schema AS jsonb), objective = :objective, "
            "updated_at = now() WHERE slug = 'decision_roadmap'"
        ),
        {"schema": json.dumps(DECISION_QUESTION_SCHEMA), "objective": DECISION_OBJECTIVE},
    )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE wizard_stages SET question_schema = NULL, "
            "objective = 'Not yet implemented in the vertical slice.' WHERE slug = 'decision_roadmap'"
        )
    )
    for table in TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
    for table in TABLES:
        op.drop_table(table)
    op.execute("DROP FUNCTION IF EXISTS reject_update()")
    op.execute("DROP FUNCTION IF EXISTS evidence_records_guard()")
