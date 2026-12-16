"""Immutable NCCQ proposal revisions, cells and command receipts."""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import BigInteger, CHAR, Index, Numeric, PrimaryKeyConstraint, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base_class import Base
from app.modules.project_master_data.nccq_history_models import (
    ADMISSIONS, BINDING, HANDOFF_ITEMS, SCOPE, UTC, NccqScope, checks, digests, fk, pg_checks, receipt_scope, scoped_fk,
)


REVISIONS = "project_nccq_proposal_revisions"
CELLS = "project_nccq_proposal_cells"
PROPOSAL_RECEIPTS = "nccq_proposal_command_receipts"


class NccqProposalRevision(NccqScope, Base):
    __tablename__ = REVISIONS

    id: Mapped[UUID]
    revision_no: Mapped[int] = mapped_column(BigInteger)
    predecessor_id: Mapped[UUID | None]
    predecessor_no: Mapped[int | None] = mapped_column(BigInteger)
    epoch: Mapped[int] = mapped_column(BigInteger)
    group_revision_id: Mapped[UUID]
    current_confirmation_id: Mapped[UUID]
    policy_version: Mapped[int] = mapped_column(BigInteger)
    snapshot_sha256: Mapped[str] = mapped_column(CHAR(64))
    actor_user_id: Mapped[UUID]
    session_id: Mapped[UUID]
    receipt_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(UTC)

    __table_args__ = (
        PrimaryKeyConstraint(*SCOPE, "id", name="rt_b2_pk_proposal_revision"),
        UniqueConstraint(*SCOPE, "revision_no", name="rt_b2_uq_proposal_number"),
        UniqueConstraint(*SCOPE, "predecessor_id", name="rt_b2_uq_proposal_successor"),
        UniqueConstraint(*SCOPE, "id", "revision_no", name="rt_b2_uq_proposal_cas"),
        UniqueConstraint(*SCOPE, "id", "group_revision_id", "current_confirmation_id", name="rt_b2_uq_proposal_basis"),
        UniqueConstraint(*SCOPE, "receipt_id", name="rt_b2_uq_proposal_receipt"),
        UniqueConstraint(*SCOPE, "id", "receipt_id", name="rt_b2_uq_proposal_reciprocal"),
        fk("proposal_project", SCOPE, "projects", ("organization_id", "id")),
        fk("proposal_actor", ("organization_id", "actor_user_id"), "users", ("organization_id", "id")),
        fk("proposal_session", ("project_id", "actor_user_id", "session_id"),
           "workbench_sessions", ("project_id", "user_id", "id")),
        fk("proposal_admission", SCOPE, ADMISSIONS, SCOPE),
        fk("proposal_epoch", (*SCOPE, "epoch"), "project_case_policy_journal", (*SCOPE, "epoch")),
        scoped_fk("proposal_group_revision", "group_revision_id", "project_supplier_group_revisions"),
        scoped_fk("proposal_confirmation", "current_confirmation_id", "project_price_work_confirmations"),
        fk("proposal_predecessor", (*SCOPE, "predecessor_id", "predecessor_no"), REVISIONS, (*SCOPE, "id", "revision_no")),
        fk("proposal_created_by_receipt", (*SCOPE, "actor_user_id", "session_id", "receipt_id"),
           PROPOSAL_RECEIPTS, (*SCOPE, "actor_user_id", "session_id", "id")),
        *checks("proposal", versions="epoch = 1 AND policy_version = 1",
                predecessor="(revision_no = 1 AND predecessor_id IS NULL AND predecessor_no IS NULL) OR "
                "(revision_no > 1 AND predecessor_id IS NOT NULL AND predecessor_id <> id "
                "AND predecessor_no IS NOT NULL AND predecessor_no = revision_no - 1)"),
        *digests("proposal", "snapshot_sha256"),
    )


class NccqProposalCell(NccqScope, Base):
    __tablename__ = CELLS

    revision_id: Mapped[UUID]
    line_id: Mapped[UUID]
    slot_id: Mapped[UUID]
    group_revision_id: Mapped[UUID]
    current_confirmation_id: Mapped[UUID]
    group_id: Mapped[UUID]
    supplier_id: Mapped[UUID]
    state: Mapped[str] = mapped_column(Text)
    amount_vnd: Mapped[Decimal | None] = mapped_column(Numeric)
    material_sha256: Mapped[str] = mapped_column(CHAR(64))
    price_sha256: Mapped[str] = mapped_column(CHAR(64))
    terms_sha256: Mapped[str] = mapped_column(CHAR(64))
    history_supplier_id: Mapped[UUID | None]
    provenance: Mapped[dict] = mapped_column(BINDING)

    __table_args__ = (
        PrimaryKeyConstraint(*SCOPE, "revision_id", "line_id", "slot_id", name="rt_b2_pk_proposal_cell"),
        Index("rt_b2_ix_proposal_cell_group", *SCOPE, "revision_id", "group_id", "slot_id", "line_id"),
        fk("cell_parent", (*SCOPE, "revision_id", "group_revision_id", "current_confirmation_id"),
           REVISIONS, (*SCOPE, "id", "group_revision_id", "current_confirmation_id")),
        fk("cell_group", (*SCOPE, "group_revision_id", "group_id"),
           "project_supplier_group_snapshots", (*SCOPE, "revision_id", "group_id")),
        fk("cell_member", (*SCOPE, "group_revision_id", "line_id"),
           "project_supplier_group_members", (*SCOPE, "revision_id", "line_id")),
        fk("cell_slot", (*SCOPE, "group_revision_id", "slot_id"),
           "project_supplier_group_slots", (*SCOPE, "revision_id", "slot_id")),
        fk("cell_supplier", ("organization_id", "supplier_id"), "suppliers", ("organization_id", "id")),
        fk("cell_confirmation_line", (*SCOPE, "current_confirmation_id", "line_id"),
           "project_price_work_confirmation_lines", (*SCOPE, "confirmation_id", "line_id")),
        fk("cell_history", (*SCOPE, "current_confirmation_id", "line_id", "history_supplier_id"),
           HANDOFF_ITEMS, (*SCOPE, "confirmation_id", "line_id", "supplier_id")),
        *checks("cell", amount_state="(state IN ('EMPTY','CLEARED') AND amount_vnd IS NULL) OR "
                "(state IN ('AUTO','HISTORY','MANUAL') AND amount_vnd IS NOT NULL)",
                history="(state = 'HISTORY' AND history_supplier_id IS NOT NULL AND history_supplier_id = supplier_id) "
                "OR (state <> 'HISTORY' AND history_supplier_id IS NULL)"),
        *pg_checks("cell", amount_range="amount_vnd BETWEEN 1 AND 999999999999999999 AND scale(amount_vnd) = 0",
                   provenance="jsonb_typeof(provenance) = 'object'"),
        *digests("cell", "material_sha256", "price_sha256", "terms_sha256"),
    )


class NccqProposalReceipt(NccqScope, Base):
    __tablename__ = PROPOSAL_RECEIPTS

    id: Mapped[UUID]
    namespace: Mapped[str] = mapped_column(Text)
    command_id: Mapped[UUID]
    operation: Mapped[str] = mapped_column(Text)
    contract_version: Mapped[str] = mapped_column(Text)
    actor_user_id: Mapped[UUID]
    session_id: Mapped[UUID]
    auth_incarnation_sha256: Mapped[str] = mapped_column(CHAR(64))
    epoch: Mapped[int] = mapped_column(BigInteger)
    expected_revision_id: Mapped[UUID | None]
    expected_revision_no: Mapped[int] = mapped_column(BigInteger)
    result_revision_id: Mapped[UUID | None]
    created_revision_id: Mapped[UUID | None]
    outcome_kind: Mapped[str] = mapped_column(Text)
    audit_id: Mapped[UUID]
    audit_entity_id: Mapped[UUID]
    request_sha256: Mapped[str] = mapped_column(CHAR(64))
    invocation_binding: Mapped[dict] = mapped_column(BINDING)
    outcome_binding: Mapped[dict] = mapped_column(BINDING)
    created_at: Mapped[datetime] = mapped_column(UTC)

    __table_args__ = (
        PrimaryKeyConstraint(*SCOPE, "id", name="rt_b2_pk_proposal_receipt"),
        UniqueConstraint("namespace", "command_id", name="rt_b2_uq_proposal_command"),
        UniqueConstraint(*SCOPE, "actor_user_id", "session_id", "id", name="rt_b2_uq_proposal_actor_session"),
        UniqueConstraint("audit_id", name="rt_b2_uq_proposal_audit"),
        Index("rt_b2_ix_proposal_command", *SCOPE, "actor_user_id", "namespace", "command_id"),
        *receipt_scope("proposal_receipt"),
        fk("proposal_receipt_epoch", (*SCOPE, "epoch"), "project_case_policy_journal", (*SCOPE, "epoch")),
        fk("proposal_expected_revision", (*SCOPE, "expected_revision_id", "expected_revision_no"),
           REVISIONS, (*SCOPE, "id", "revision_no"), use_alter=True),
        scoped_fk("proposal_result_revision", "result_revision_id", REVISIONS, use_alter=True,
                  deferrable=True, initially="DEFERRED"),
        fk("proposal_created_revision", (*SCOPE, "created_revision_id", "id"), REVISIONS,
           (*SCOPE, "id", "receipt_id"), use_alter=True, deferrable=True, initially="DEFERRED"),
        *checks("proposal_receipt", contract="namespace = 'nccq-proposal' AND contract_version = 'nccq-proposal-v1' "
                "AND operation IN ('patch','fill','refresh') AND epoch = 1 AND audit_entity_id = project_id",
                cas="expected_revision_no >= 0 AND (expected_revision_no = 0) = (expected_revision_id IS NULL)",
                outcome="(outcome_kind = 'CHANGE' AND created_revision_id IS NOT NULL "
                "AND result_revision_id = created_revision_id AND result_revision_id IS NOT NULL "
                "AND result_revision_id IS DISTINCT FROM expected_revision_id) OR "
                "(outcome_kind = 'NOOP' AND created_revision_id IS NULL "
                "AND result_revision_id IS NOT DISTINCT FROM expected_revision_id)"),
        *pg_checks("proposal_receipt", bindings="jsonb_typeof(invocation_binding) = 'object' "
                   "AND jsonb_typeof(outcome_binding) = 'object'"),
        *digests("proposal_receipt", "auth_incarnation_sha256", "request_sha256"),
    )


PROPOSAL_FACTS = (NccqProposalRevision, NccqProposalCell, NccqProposalReceipt)
