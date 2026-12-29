"""risk register, pseudonymous respondents and consents (EEAIM v2.0 SRS E10-01, E03)

Revision ID: c2d9e6f1a734
Revises: b8e3f1a6c925
Create Date: 2026-12-29 15:00:00.000000

- risks: the venture's material risk register by stakeholder and 5P lens.
  A critical residual risk that is open or accepted blocks a live pilot.
- respondents: pseudonymous research participants (code R-001...). No names
  or contact details are stored (privacy approval pending, SRS NFR-02).
- consents: consent history per respondent. A trigger allows exactly one
  change -- recording a withdrawal -- so the history can't be rewritten.
- evidence_records.respondent_id / consent_id: which respondent and consent
  an interview rests on (composite FKs keep both in the same venture).

Every table carries organization_id under forced RLS, like b8e3f1a6c925.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'c2d9e6f1a734'
down_revision: Union[str, Sequence[str], None] = 'b8e3f1a6c925'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CURRENT_ORG = "NULLIF(current_setting('app.current_organization_id', true), '')::uuid"
CONDITION = f"organization_id = {CURRENT_ORG}"

LENSES = ("purpose", "people", "profit", "planet", "partnerships")
CATEGORIES = ("privacy", "safety", "discrimination", "financial", "partner", "other")
SEVERITIES = ("low", "medium", "high", "critical")
RISK_STATUSES = ("open", "mitigated", "accepted", "closed")
ELIGIBILITY = ("eligible", "ineligible", "unknown")
TABLES = ("consents", "respondents", "risks")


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


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "risks",
        *_tenant_columns(),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("stakeholder", sa.String(200), nullable=False, server_default=""),
        sa.Column("lens", sa.String(16), nullable=False),
        sa.Column("category", sa.String(16), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("residual_severity", sa.String(8), nullable=False),
        sa.Column("mitigation", sa.Text(), nullable=False, server_default=""),
        sa.Column("owner", sa.String(100), nullable=False, server_default=""),
        sa.Column("status", sa.String(12), nullable=False, server_default="open"),
        _user_fk("created_by"),
        _user_fk("updated_by"),
        sa.Column("row_version", sa.Integer(), nullable=False, server_default="1"),
        *_timestamps(),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 200", name="ck_risk_title"),
        sa.CheckConstraint("char_length(description) <= 4000", name="ck_risk_description"),
        sa.CheckConstraint("char_length(mitigation) <= 4000", name="ck_risk_mitigation_length"),
        sa.CheckConstraint(_in("lens", LENSES), name="ck_risk_lens"),
        sa.CheckConstraint(_in("category", CATEGORIES), name="ck_risk_category"),
        sa.CheckConstraint(_in("severity", SEVERITIES), name="ck_risk_severity"),
        sa.CheckConstraint(_in("residual_severity", SEVERITIES), name="ck_risk_residual_severity"),
        sa.CheckConstraint(_in("status", RISK_STATUSES), name="ck_risk_status"),
        # A risk can't be called mitigated or closed without saying how.
        sa.CheckConstraint(
            "status NOT IN ('mitigated', 'closed') OR char_length(btrim(mitigation)) > 0",
            name="ck_risk_mitigation_required",
        ),
    )

    op.create_table(
        "respondents",
        *_tenant_columns(),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("code", sa.String(16), nullable=False),
        sa.Column("segment", sa.String(200), nullable=False, server_default=""),
        sa.Column("recruitment_channel", sa.String(200), nullable=False, server_default=""),
        sa.Column("eligibility", sa.String(12), nullable=False, server_default="unknown"),
        sa.Column("eligibility_note", sa.String(500), nullable=False, server_default=""),
        _user_fk("created_by"),
        *_timestamps(),
        sa.CheckConstraint(_in("eligibility", ELIGIBILITY), name="ck_respondent_eligibility"),
        sa.UniqueConstraint("venture_id", "number", name="uq_respondent_venture_number"),
        sa.UniqueConstraint("venture_id", "code", name="uq_respondent_venture_code"),
        sa.UniqueConstraint("id", "venture_id", name="uq_respondent_id_venture"),
    )

    op.create_table(
        "consents",
        *_tenant_columns(),
        _uuid("respondent_id", nullable=False),
        sa.Column("purpose", sa.String(500), nullable=False),
        sa.Column("scope", sa.String(500), nullable=False, server_default=""),
        sa.Column("instrument_version", sa.String(100), nullable=False, server_default=""),
        sa.Column("captured_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("withdrawal_note", sa.String(500), nullable=True),
        _user_fk("recorded_by"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["respondent_id", "venture_id"], ["respondents.id", "respondents.venture_id"],
            name="fk_consent_respondent_same_venture",
        ),
        sa.CheckConstraint("char_length(btrim(purpose)) > 0", name="ck_consent_purpose"),
        sa.UniqueConstraint("id", "venture_id", name="uq_consent_id_venture"),
        sa.UniqueConstraint("id", "respondent_id", name="uq_consent_id_respondent"),
    )

    for table, columns in (
        ("risks", ("organization_id", "venture_id")),
        ("respondents", ("organization_id", "venture_id")),
        ("consents", ("organization_id", "venture_id", "respondent_id")),
    ):
        for column in columns:
            op.create_index(f"ix_{table}_{column}", table, [column])

    # Evidence -> respondent and consent, kept inside one venture, and the
    # consent must belong to that respondent.
    op.add_column("evidence_records", _uuid("respondent_id", nullable=True))
    op.add_column("evidence_records", _uuid("consent_id", nullable=True))
    op.create_foreign_key(
        "fk_evidence_respondent_same_venture", "evidence_records", "respondents",
        ["respondent_id", "venture_id"], ["id", "venture_id"],
    )
    op.create_foreign_key(
        "fk_evidence_consent_of_respondent", "evidence_records", "consents",
        ["consent_id", "respondent_id"], ["id", "respondent_id"],
    )
    op.create_check_constraint(
        "ck_evidence_consent_needs_respondent", "evidence_records",
        "consent_id IS NULL OR respondent_id IS NOT NULL",
    )
    op.create_index("ix_evidence_records_respondent_id", "evidence_records", ["respondent_id"])
    op.create_index("ix_evidence_records_consent_id", "evidence_records", ["consent_id"])

    # Consent history is immutable: the only allowed change is recording a
    # withdrawal once (SRS 6.2 "Immutable consent history").
    op.execute(
        """
        CREATE FUNCTION consents_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.withdrawn_at IS NOT NULL THEN
                RAISE EXCEPTION 'consent is already withdrawn and immutable' USING ERRCODE = 'check_violation';
            END IF;
            IF NEW.withdrawn_at IS NULL
               OR (to_jsonb(NEW) - 'withdrawn_at' - 'withdrawal_note')
                  IS DISTINCT FROM (to_jsonb(OLD) - 'withdrawn_at' - 'withdrawal_note') THEN
                RAISE EXCEPTION 'consent records are immutable except for withdrawal'
                    USING ERRCODE = 'check_violation';
            END IF;
            RETURN NEW;
        END $$
        """
    )
    op.execute(
        "CREATE TRIGGER consents_guard BEFORE UPDATE ON consents FOR EACH ROW EXECUTE FUNCTION consents_guard()"
    )

    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} FOR ALL USING ({CONDITION}) WITH CHECK ({CONDITION})")


def downgrade() -> None:
    op.drop_index("ix_evidence_records_consent_id", table_name="evidence_records")
    op.drop_index("ix_evidence_records_respondent_id", table_name="evidence_records")
    op.drop_constraint("ck_evidence_consent_needs_respondent", "evidence_records", type_="check")
    op.drop_constraint("fk_evidence_consent_of_respondent", "evidence_records", type_="foreignkey")
    op.drop_constraint("fk_evidence_respondent_same_venture", "evidence_records", type_="foreignkey")
    op.drop_column("evidence_records", "consent_id")
    op.drop_column("evidence_records", "respondent_id")
    for table in TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
    for table in TABLES:
        op.drop_table(table)
    op.execute("DROP FUNCTION IF EXISTS consents_guard()")
