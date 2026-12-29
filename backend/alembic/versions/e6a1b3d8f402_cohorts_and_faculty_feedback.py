"""cohorts, cohort roles and faculty feedback (EEAIM v2.0 SRS E11-01, WF-01)

Revision ID: e6a1b3d8f402
Revises: d4f7a2c9e815
Create Date: 2026-12-29 19:00:00.000000

- cohorts: courses/terms inside an organization (the institution).
- cohort_members: faculty or student, per cohort. A cohort role is separate
  from organization membership and from venture membership (SRS 6.6).
- ventures.cohort_id: the cohort a venture belongs to (nullable).
- faculty_feedback: written feedback on a venture (optionally one stage);
  append-only.

Access between users of one organization (team isolation, faculty
read-only) is enforced server-side in app/access.py; RLS keeps isolating
organizations from each other, as before.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'e6a1b3d8f402'
down_revision: Union[str, Sequence[str], None] = 'd4f7a2c9e815'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CURRENT_ORG = "NULLIF(current_setting('app.current_organization_id', true), '')::uuid"
CONDITION = f"organization_id = {CURRENT_ORG}"
TABLES = ("faculty_feedback", "cohort_members", "cohorts")


def _uuid(name: str, *args, **kwargs) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), *args, **kwargs)


def _org() -> sa.Column:
    return _uuid("organization_id", sa.ForeignKey("organizations.id"), nullable=False)


def _pk() -> sa.Column:
    return _uuid("id", primary_key=True, server_default=sa.text("gen_random_uuid()"))


def _created() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "cohorts",
        _pk(),
        _org(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("term", sa.String(100), nullable=False, server_default=""),
        _uuid("created_by", sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        _created(),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name="ck_cohort_name"),
        sa.UniqueConstraint("id", "organization_id", name="uq_cohort_id_org"),
    )
    op.create_table(
        "cohort_members",
        _pk(),
        _org(),
        _uuid("cohort_id", nullable=False),
        _uuid("user_id", sa.ForeignKey("users.id"), nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        _uuid("added_by", sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        _created(),
        sa.ForeignKeyConstraint(
            ["cohort_id", "organization_id"], ["cohorts.id", "cohorts.organization_id"],
            name="fk_cohort_member_same_org",
        ),
        sa.CheckConstraint("role IN ('faculty', 'student')", name="ck_cohort_member_role"),
        sa.UniqueConstraint("cohort_id", "user_id", name="uq_cohort_member"),
    )
    op.create_table(
        "faculty_feedback",
        _pk(),
        _org(),
        _uuid("venture_id", sa.ForeignKey("ventures.id"), nullable=False),
        sa.Column("stage_slug", sa.String(40), nullable=True),
        _uuid("author_id", sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        _created(),
        sa.CheckConstraint("char_length(btrim(body)) BETWEEN 1 AND 4000", name="ck_faculty_feedback_body"),
    )
    op.add_column("ventures", _uuid("cohort_id", nullable=True))
    op.create_foreign_key(
        "fk_venture_cohort_same_org", "ventures", "cohorts", ["cohort_id", "organization_id"], ["id", "organization_id"]
    )

    for table, columns in (
        ("cohorts", ("organization_id",)),
        ("cohort_members", ("organization_id", "cohort_id", "user_id")),
        ("faculty_feedback", ("organization_id", "venture_id")),
    ):
        for column in columns:
            op.create_index(f"ix_{table}_{column}", table, [column])
    op.create_index("ix_ventures_cohort_id", "ventures", ["cohort_id"])

    # Feedback is a record: never edited (reject_update() from b8e3f1a6c925).
    op.execute(
        "CREATE TRIGGER faculty_feedback_immutable BEFORE UPDATE ON faculty_feedback "
        "FOR EACH ROW EXECUTE FUNCTION reject_update()"
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} FOR ALL USING ({CONDITION}) WITH CHECK ({CONDITION})")


def downgrade() -> None:
    op.drop_index("ix_ventures_cohort_id", table_name="ventures")
    op.drop_constraint("fk_venture_cohort_same_org", "ventures", type_="foreignkey")
    op.drop_column("ventures", "cohort_id")
    for table in TABLES:
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table}")
    for table in TABLES:
        op.drop_table(table)
