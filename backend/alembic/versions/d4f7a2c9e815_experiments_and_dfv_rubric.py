"""experiment registry and versioned DFV rubric (EEAIM v2.0 SRS E08, E07)

Revision ID: d4f7a2c9e815
Revises: c2d9e6f1a734
Create Date: 2026-12-29 17:00:00.000000

- experiments / experiment_versions / experiment_observations: preregistered
  experiments. Versions are immutable (a trigger rejects UPDATE); amending a
  registered protocol adds a version. Observations are append-only and must
  name an evidence record of the same venture.
- dfv_rubric_versions: a global, read-only reference table (like
  wizard_stages), seeded with rubric dfv-2027.1.
- dfv_assessments: append-only criterion ratings (AI or human); the latest
  row per criterion is current, earlier ones are the history.

Tenant tables carry organization_id under forced RLS, like c2d9e6f1a734.
"""
import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd4f7a2c9e815'
down_revision: Union[str, Sequence[str], None] = 'c2d9e6f1a734'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CURRENT_ORG = "NULLIF(current_setting('app.current_organization_id', true), '')::uuid"
CONDITION = f"organization_id = {CURRENT_ORG}"
TENANT_TABLES = ("experiment_observations", "experiment_versions", "experiments", "dfv_assessments")

EXPERIMENT_STATES = ("draft", "registered", "running", "completed", "cancelled")
METHOD_TYPES = (
    "interviews", "baseline_log", "competitor_check", "concierge_pilot", "technical_test",
    "pricing_test", "landing_page", "legal_review", "other",
)
RATINGS = ("strong", "moderate", "weak", "unknown")

RUBRIC_KEY = "dfv-2027.1"
RUBRIC = {
    "dimensions": {
        "desirability": ["problem_severity", "demand_evidence", "willingness_to_pay", "differentiation_appeal"],
        "feasibility": ["technical_complexity", "resources_and_team", "regulatory_barriers", "time_to_market"],
        "viability": ["market_size", "revenue_model", "unit_economics", "defensibility"],
    },
    "weights": {},  # every criterion weight 1 (see app/evidence/dfv_rubric.py)
    "points": {"strong": 100, "moderate": 60, "weak": 20},
    "missing_data_policy": "exclude_and_disclose",
}


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _uuid(name: str, *args, **kwargs) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kwargs)


def _tenant() -> list[sa.Column]:
    return [
        _uuid("id", primary_key=True, server_default=sa.text("gen_random_uuid()")),
        _uuid("organization_id", sa.ForeignKey("organizations.id"), nullable=False),
        _uuid("venture_id", sa.ForeignKey("ventures.id"), nullable=False),
    ]


def _user(name: str) -> sa.Column:
    return _uuid(name, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


def _created() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "experiments",
        *_tenant(),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("key", sa.String(16), nullable=False),
        _uuid("hypothesis_id", nullable=True),
        sa.Column("title", sa.String(300), nullable=False),
        sa.Column("state", sa.String(12), nullable=False, server_default="draft"),
        sa.Column("current_version_no", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source", sa.String(10), nullable=False, server_default="founder"),
        sa.Column("source_ref", sa.String(64), nullable=True),
        sa.Column("registered_at", sa.DateTime(timezone=True), nullable=True),
        _user("created_by"),
        _created(),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(
            ["hypothesis_id", "venture_id"], ["hypotheses.id", "hypotheses.venture_id"],
            name="fk_experiment_hypothesis_same_venture",
        ),
        sa.CheckConstraint(_in("state", EXPERIMENT_STATES), name="ck_experiment_state"),
        sa.CheckConstraint("source IN ('ai_plan', 'founder')", name="ck_experiment_source"),
        sa.CheckConstraint("char_length(title) BETWEEN 1 AND 300", name="ck_experiment_title"),
        sa.UniqueConstraint("venture_id", "number", name="uq_experiment_venture_number"),
        sa.UniqueConstraint("venture_id", "key", name="uq_experiment_venture_key"),
        sa.UniqueConstraint("id", "venture_id", name="uq_experiment_id_venture"),
    )

    op.create_table(
        "experiment_versions",
        *_tenant(),
        _uuid("experiment_id", nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("assumption_tested", sa.Text(), nullable=False, server_default=""),
        sa.Column("method_type", sa.String(20), nullable=False, server_default="other"),
        sa.Column("method", sa.Text(), nullable=False, server_default=""),
        sa.Column("participants", sa.String(500), nullable=False, server_default=""),
        sa.Column("sample_size", sa.Integer(), nullable=True),
        sa.Column("metric", sa.String(300), nullable=False, server_default=""),
        sa.Column("unit", sa.String(50), nullable=False, server_default=""),
        sa.Column("comparator", sa.String(10), nullable=False, server_default="at_least"),
        sa.Column("pass_threshold", sa.Numeric(18, 4), nullable=True),
        sa.Column("fail_threshold", sa.Numeric(18, 4), nullable=True),
        sa.Column("critical", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("duration_weeks", sa.Integer(), nullable=True),
        sa.Column("budget", sa.String(200), nullable=False, server_default=""),
        sa.Column("stop_rule", sa.String(500), nullable=False, server_default=""),
        sa.Column("amendment_reason", sa.String(500), nullable=True),
        _user("created_by"),
        _created(),
        sa.ForeignKeyConstraint(
            ["experiment_id", "venture_id"], ["experiments.id", "experiments.venture_id"],
            name="fk_experiment_version_same_venture",
        ),
        sa.CheckConstraint(_in("method_type", METHOD_TYPES), name="ck_experiment_version_method_type"),
        sa.CheckConstraint("comparator IN ('at_least', 'at_most')", name="ck_experiment_version_comparator"),
        sa.CheckConstraint("sample_size IS NULL OR sample_size > 0", name="ck_experiment_version_sample_size"),
        sa.UniqueConstraint("experiment_id", "version_no", name="uq_experiment_version_no"),
        sa.UniqueConstraint("id", "venture_id", name="uq_experiment_version_id_venture"),
    )

    op.create_table(
        "experiment_observations",
        *_tenant(),
        _uuid("experiment_version_id", nullable=False),
        _uuid("evidence_id", nullable=False),
        sa.Column("value", sa.Numeric(18, 4), nullable=False),
        sa.Column("sample_n", sa.Integer(), nullable=False),
        sa.Column("notes", sa.String(2000), nullable=False, server_default=""),
        _user("recorded_by"),
        _created(),
        sa.ForeignKeyConstraint(
            ["experiment_version_id", "venture_id"], ["experiment_versions.id", "experiment_versions.venture_id"],
            name="fk_observation_version_same_venture",
        ),
        sa.ForeignKeyConstraint(
            ["evidence_id", "venture_id"], ["evidence_records.id", "evidence_records.venture_id"],
            name="fk_observation_evidence_same_venture",
        ),
        sa.CheckConstraint("sample_n >= 0", name="ck_observation_sample_n"),
    )

    op.create_table(
        "dfv_rubric_versions",
        _uuid("id", primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("key", sa.String(32), nullable=False, unique=True),
        sa.Column("definition", postgresql.JSONB(), nullable=False),
        _created(),
    )
    op.get_bind().execute(
        sa.text("INSERT INTO dfv_rubric_versions (key, definition) VALUES (:key, CAST(:definition AS jsonb))"),
        {"key": RUBRIC_KEY, "definition": json.dumps(RUBRIC)},
    )

    op.create_table(
        "dfv_assessments",
        *_tenant(),
        _uuid("rubric_version_id", sa.ForeignKey("dfv_rubric_versions.id"), nullable=False),
        sa.Column("dimension", sa.String(16), nullable=False),
        sa.Column("criterion", sa.String(40), nullable=False),
        sa.Column("rating", sa.String(10), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column("evidence_ids", postgresql.ARRAY(postgresql.UUID(as_uuid=True)), nullable=False,
                  server_default=sa.text("'{}'::uuid[]")),
        sa.Column("assessor_kind", sa.String(8), nullable=False),
        _user("assessor_user_id"),
        sa.Column("reason", sa.String(1000), nullable=True),
        _created(),
        sa.CheckConstraint(_in("rating", RATINGS), name="ck_dfv_assessment_rating"),
        sa.CheckConstraint("dimension IN ('desirability', 'feasibility', 'viability')", name="ck_dfv_assessment_dimension"),
        sa.CheckConstraint("assessor_kind IN ('ai', 'human')", name="ck_dfv_assessment_assessor"),
        # A human re-rating always says why (S09-03).
        sa.CheckConstraint(
            "assessor_kind <> 'human' OR char_length(btrim(coalesce(reason, ''))) > 0",
            name="ck_dfv_assessment_human_reason",
        ),
    )

    for table, columns in (
        ("experiments", ("organization_id", "venture_id")),
        ("experiment_versions", ("organization_id", "venture_id", "experiment_id")),
        ("experiment_observations", ("organization_id", "venture_id", "experiment_version_id", "evidence_id")),
        ("dfv_assessments", ("organization_id", "venture_id")),
    ):
        for column in columns:
            op.create_index(f"ix_{table}_{column}", table, [column])

    # Immutable records: reject_update() comes from b8e3f1a6c925.
    for table in ("experiment_versions", "experiment_observations", "dfv_assessments"):
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE ON {table} FOR EACH ROW EXECUTE FUNCTION reject_update()"
        )

    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} FOR ALL USING ({CONDITION}) WITH CHECK ({CONDITION})")
    # The rubric is shared reference data: readable by the app, written only here.
    op.execute("REVOKE INSERT, UPDATE, DELETE ON dfv_rubric_versions FROM venture_app, venture_service")


def downgrade() -> None:
    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
    for table in TENANT_TABLES:
        op.drop_table(table)
    op.drop_table("dfv_rubric_versions")
