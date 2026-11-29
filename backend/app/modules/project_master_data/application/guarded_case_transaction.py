"""Internal transaction owner for dormant, predeclared Project asset-line changes."""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import _open_guarded_case_session
from app.modules.project_master_data.case_policy_models import ProjectCasePolicy
from app.modules.project_master_data.models import Project, ProjectAssetLine, ProjectWorkflowStatus


class GuardedCaseError(RuntimeError):
    pass


@dataclass(frozen=True, order=True)
class CaseLine:
    organization_id: UUID
    project_id: UUID
    line_id: UUID

    @property
    def project_scope(self) -> tuple[UUID, UUID]:
        return self.organization_id, self.project_id


@dataclass(frozen=True)
class LineState:
    row_version: int
    asset_name: str


@contextmanager
def guarded_case_transaction(
    *,
    targets: Mapping[CaseLine, int],
    dependencies: Mapping[CaseLine, int] | None = None,
) -> Iterator["_GuardedCaseTransaction"]:
    """Own the outer commit. Only the narrow asset-name operation is supported here."""
    with _open_guarded_case_session() as db, db.begin():
        owner = _GuardedCaseTransaction(db, dict(targets), dict(dependencies or {}))
        try:
            yield owner
            owner._validate_after_flush()
        finally:
            owner._clear()


class _GuardedCaseTransaction:
    def __init__(
        self, db: Session, targets: dict[CaseLine, int], dependencies: dict[CaseLine, int]
    ) -> None:
        if not targets or targets.keys() & dependencies.keys():
            raise GuardedCaseError("Declare writable targets and distinct read-only dependencies")
        self.__session = db
        self._targets = targets
        self._dependencies = dependencies
        self._expected_names: dict[CaseLine, str] = {}
        self._writes: set[CaseLine] = set()
        self._rows: dict[CaseLine, ProjectAssetLine] = {}
        self._open = True
        self._active_savepoints = 0
        declarations = targets | dependencies
        for organization_id, project_id in sorted({key.project_scope for key in declarations}):
            project = db.scalar(
                select(Project)
                .where(Project.organization_id == organization_id, Project.id == project_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if project is None or project.status != ProjectWorkflowStatus.DRAFT:
                raise GuardedCaseError("Scoped DRAFT Project required")
            policy = db.get(
                ProjectCasePolicy, (organization_id, project_id), populate_existing=True
            )
            if policy is None or (
                policy.mode,
                policy.epoch,
                policy.row_version,
                policy.current_journal_epoch,
            ) != ("V1", 0, 1, None):
                raise GuardedCaseError("Explicit dormant V1 policy required")
        for key, version in sorted(declarations.items()):
            row = db.scalar(
                select(ProjectAssetLine)
                .where(
                    ProjectAssetLine.project_id == key.project_id,
                    ProjectAssetLine.id == key.line_id,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if row is None or row.row_version != version:
                raise GuardedCaseError(f"Scoped line version changed for {key.line_id}")
            self._rows[key] = row

    def read_line(self, key: CaseLine) -> LineState:
        row = self._row(key)
        return LineState(row.row_version, row.asset_name)

    def register_asset_name(self, key: CaseLine, expected_name: str) -> None:
        self._writable_row(key)
        if key in self._expected_names:
            raise GuardedCaseError("Line target already registered")
        self._expected_names[key] = expected_name

    def stage_asset_name(self, key: CaseLine, name: str) -> None:
        row = self._writable_row(key)
        if key in self._writes or row.asset_name == name:
            raise GuardedCaseError("Stage one changed asset name per line target")
        row.asset_name = name
        self._writes.add(key)

    @contextmanager
    def begin_nested(self) -> Iterator["_GuardedCaseTransaction"]:
        self._require_open()
        expected = self._expected_names.copy()
        staged = self._writes.copy()
        self._active_savepoints += 1
        try:
            with self.__session.begin_nested():
                yield self
        except BaseException:
            self._expected_names = expected
            self._writes = staged
            raise
        finally:
            self._active_savepoints -= 1

    def _require_open(self) -> None:
        if not self._open:
            raise GuardedCaseError("Guarded case transaction is closed")

    def _row(self, key: CaseLine) -> ProjectAssetLine:
        self._require_open()
        if key not in self._rows:
            raise GuardedCaseError("Line was not declared for this transaction")
        return self._rows[key]

    def _writable_row(self, key: CaseLine) -> ProjectAssetLine:
        row = self._row(key)
        if key not in self._targets:
            raise GuardedCaseError("Line is a read-only dependency")
        return row

    def _validate_after_flush(self) -> None:
        if self._active_savepoints:
            raise GuardedCaseError("Close all savepoints before outer validation")
        self.__session.flush()
        if not self._writes or self._writes != self._expected_names.keys():
            raise GuardedCaseError("Each staged line must have exactly one registration")
        for key in sorted(self._writes | self._dependencies.keys()):
            row = self._rows[key]
            self.__session.refresh(row)
            if key in self._writes:
                expected = LineState(self._targets[key] + 1, self._expected_names[key])
                if LineState(row.row_version, row.asset_name) != expected:
                    raise GuardedCaseError(f"Final line state changed for {key.line_id}")
            elif row.row_version != self._dependencies[key]:
                raise GuardedCaseError(f"Final dependency version changed for {key.line_id}")

    def _clear(self) -> None:
        self._open = False
        self._expected_names.clear()
        self._writes.clear()
        self._rows.clear()
        self._targets.clear()
        self._dependencies.clear()
