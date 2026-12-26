"""Append-only supplier reference snapshots. Application grants belong to provisioning."""
from alembic import op

revision = "b2252c0f0002"
down_revision = "b2252c0f0001"


def upgrade():
    op.execute("""
CREATE TABLE b07_reference_set (
    organization_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    group_id uuid NOT NULL,
    group_revision uuid NOT NULL,
    slot_id uuid NOT NULL,
    supplier_id uuid NOT NULL,
    document_id uuid NOT NULL,
    returned_revision_id uuid NOT NULL,
    admitted_receipt_id uuid NOT NULL,
    confirm_event_id uuid NOT NULL,
    command_id uuid NOT NULL,
    actor_id uuid NOT NULL,
    session_id uuid NOT NULL,
    request_sha256 text NOT NULL CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
    sent_sha256 text NOT NULL CHECK (sent_sha256 ~ '^[0-9a-f]{64}$'),
    grid_sha256 text NOT NULL CHECK (grid_sha256 ~ '^[0-9a-f]{64}$'),
    source_sha256 text NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    receipt_sha256 text NOT NULL CHECK (receipt_sha256 ~ '^[0-9a-f]{64}$'),
    line_count integer NOT NULL CHECK (line_count BETWEEN 1 AND 150),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (organization_id, project_id, id),
    UNIQUE (organization_id, project_id, group_id, slot_id, document_id, returned_revision_id),
    UNIQUE (organization_id, project_id, command_id),
    UNIQUE (confirm_event_id),
    FOREIGN KEY (organization_id, project_id, document_id, returned_revision_id)
        REFERENCES document_revisions(organization_id, project_id, document_id, id),
    FOREIGN KEY (organization_id, actor_id, project_id, confirm_event_id)
        REFERENCES audit_events(organization_id, actor_user_id, entity_id, id),
    FOREIGN KEY (organization_id, actor_id, project_id, admitted_receipt_id)
        REFERENCES audit_events(organization_id, actor_user_id, entity_id, id)
)
""")
    op.execute("""
CREATE TABLE b07_reference_item (
    organization_id uuid NOT NULL,
    project_id uuid NOT NULL,
    set_id uuid NOT NULL,
    line_id uuid NOT NULL,
    match_sha256 text NOT NULL CHECK (match_sha256 ~ '^[0-9a-f]{64}$'),
    terms_sha256 text NOT NULL CHECK (terms_sha256 ~ '^[0-9a-f]{64}$'),
    source_line_sha256 text NOT NULL CHECK (source_line_sha256 ~ '^[0-9a-f]{64}$'),
    canonical_asset_id uuid, variant_id uuid, technical_spec_version_id uuid,
    unit text NOT NULL CHECK (length(unit) > 0),
    currency text NOT NULL CHECK (currency = 'VND'),
    unit_price_vnd bigint NOT NULL CHECK (unit_price_vnd BETWEEN 1 AND 999999999999999999),
    PRIMARY KEY (organization_id, project_id, set_id, line_id),
    FOREIGN KEY (organization_id, project_id, set_id) REFERENCES b07_reference_set(organization_id, project_id, id),
    FOREIGN KEY (project_id, line_id) REFERENCES project_asset_lines(project_id, id)
)
""")
    op.execute("""
CREATE INDEX ix_b07_match ON b07_reference_item (organization_id, match_sha256)
""")


def downgrade():
    op.execute("DROP TABLE b07_reference_item")
    op.execute("DROP TABLE b07_reference_set")
