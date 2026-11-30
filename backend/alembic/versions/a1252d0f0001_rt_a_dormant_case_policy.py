"""Install dormant V1 Project case policy metadata."""

from alembic import op
import sqlalchemy as sa

revision = "a1252d0f0001"
down_revision = "d08a254f001a"
branch_labels = None
depends_on = None

TABLE = "project_case_policy"
OWNERSHIP = "Owned by Alembic revision a1252d0f0001: dormant V1 metadata"
DORMANT = "mode = 'V1' AND epoch = 0 AND row_version = 1 AND current_journal_epoch IS NULL"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.Column("epoch", sa.BigInteger(), nullable=False),
        sa.Column("row_version", sa.BigInteger(), nullable=False),
        sa.Column("current_journal_epoch", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("organization_id", "project_id", name="pk_rt_case_policy"),
        sa.ForeignKeyConstraint(
            ["organization_id", "project_id"],
            ["projects.organization_id", "projects.id"],
            name="fk_rt_case_policy_project",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(DORMANT, name="ck_rt_case_policy_dormant"),
        comment=OWNERSHIP,
    )


def downgrade() -> None:
    connection = op.get_bind()
    connection.execute(sa.text("LOCK TABLE ONLY project_case_policy IN ACCESS EXCLUSIVE MODE"))
    owner_matches = connection.execute(
        sa.text(
            """
            SELECT c.relkind = 'r' AND NOT c.relispartition
                AND pg_catalog.pg_get_userbyid(c.relowner) = current_user
                AND pg_catalog.obj_description(c.oid, 'pg_class') = :ownership
                AND NOT EXISTS (SELECT FROM pg_catalog.pg_inherits
                                WHERE c.oid IN (inhrelid, inhparent))
                AND NOT EXISTS (SELECT FROM pg_catalog.pg_trigger
                                WHERE tgrelid = c.oid AND NOT tgisinternal)
                AND (SELECT count(*) = 1 AND bool_and(indisprimary)
                     FROM pg_catalog.pg_index WHERE indrelid = c.oid)
            FROM pg_catalog.pg_class c
            WHERE c.oid = 'project_case_policy'::pg_catalog.regclass
            """
        ),
        {"ownership": OWNERSHIP},
    ).scalar_one()
    constraints = set(
        connection.execute(
            sa.text(
                """
                SELECT conname, convalidated, pg_catalog.pg_get_constraintdef(oid)
                FROM pg_catalog.pg_constraint
                WHERE conrelid = 'project_case_policy'::pg_catalog.regclass
                """
            )
        ).tuples()
    )
    columns = connection.execute(
        sa.text(
            """
            SELECT attname, pg_catalog.format_type(atttypid, atttypmod), attnotnull, atthasdef
            FROM pg_catalog.pg_attribute
            WHERE attrelid = 'project_case_policy'::pg_catalog.regclass
                AND attnum > 0 AND NOT attisdropped
            ORDER BY attnum
            """
        )
    ).tuples().all()
    if not owner_matches or columns != [
        ("organization_id", "uuid", True, False),
        ("project_id", "uuid", True, False),
        ("mode", "text", True, False),
        ("epoch", "bigint", True, False),
        ("row_version", "bigint", True, False),
        ("current_journal_epoch", "bigint", False, False),
        ("updated_at", "timestamp with time zone", True, False),
    ] or constraints != {
        ("pk_rt_case_policy", True, "PRIMARY KEY (organization_id, project_id)"),
        (
            "fk_rt_case_policy_project",
            True,
            "FOREIGN KEY (organization_id, project_id) "
            "REFERENCES projects(organization_id, id) ON DELETE CASCADE",
        ),
        (
            "ck_rt_case_policy_dormant",
            True,
            "CHECK (((mode = 'V1'::text) AND (epoch = 0) AND (row_version = 1) "
            "AND (current_journal_epoch IS NULL)))",
        ),
    }:
        raise RuntimeError("Dormant case policy schema ownership could not be verified")
    if connection.execute(
        sa.text(f"SELECT EXISTS (SELECT FROM project_case_policy WHERE ({DORMANT}) IS NOT TRUE)")
    ).scalar_one():
        raise RuntimeError("Dormant case policy contains values outside the reversible V1 state")
    op.drop_table(TABLE)
