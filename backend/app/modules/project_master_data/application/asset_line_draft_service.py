"""Persist an asset-line draft and its Undo/Redo entry within the owning transaction."""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.db.mixins import utc_now
from app.modules.project_master_data.models import (
    InlineEditDraft,
    InlineEditDraftStatus,
    UndoRedoActionType,
    UndoRedoStackEntry,
)


DRAFT_FIELDS = frozenset({"description", "appraised_unit_price"})


def stage_asset_line_draft(
    db: Session, *, session_id: UUID, line_id: UUID, field_key: str,
    draft_value: Any, base_value: Any, base_version: int,
    draft: InlineEditDraft | None,
) -> tuple[datetime, InlineEditDraft, UndoRedoStackEntry]:
    """Write the scoped draft selected by the caller under its existing owner fence."""
    now = utc_now()

    draft_val_dict = {"value": draft_value}
    base_val_dict = {"value": base_value} if base_value is not None else None

    if draft:
        draft.draft_value = draft_val_dict
        draft.base_value = base_val_dict
        draft.base_row_version = base_version
        draft.updated_at = now
    else:
        draft = InlineEditDraft(
            session_id=session_id,
            target_type="ProjectAssetLine",
            target_id=line_id,
            field_key=field_key,
            draft_value=draft_val_dict,
            base_value=base_val_dict,
            base_row_version=base_version,
            status=InlineEditDraftStatus.DRAFT,
            updated_at=now
        )
        db.add(draft)

    max_seq = db.query(func.max(UndoRedoStackEntry.sequence_no)).filter(UndoRedoStackEntry.session_id == session_id).scalar() or 0
    stack = UndoRedoStackEntry(
        session_id=session_id,
        sequence_no=max_seq + 1,
        target_type="ProjectAssetLine",
        target_id=line_id,
        field_key=field_key,
        after_value=draft_val_dict,
        before_value=base_val_dict,
        action_type=UndoRedoActionType.EDIT
    )
    db.add(stack)

    return now, draft, stack
