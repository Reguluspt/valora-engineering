"""Reflected RT-A.3 metadata and ordinary append-only rights."""

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

from app.modules.project_master_data.price_work_models import (
    PriceWorkBusinessCommandReceipt, PriceWorkConfirmation, PriceWorkConfirmationLine, PriceWorkConfirmationPair,
    PriceWorkConfirmationWithdrawal, PriceWorkSelection, PriceWorkSourceInput, PriceWorkSourceRetirement,
    PriceWorkSourceRevision,
)
from tests.test_rt_a2_cutover_postgresql import roles as _roles

roles = _roles


def test_successor_catalog_matches_mapped_price_work_facts(roles):
    with roles[0].connect() as connection:
        assert connection.execute(text("SELECT version_num FROM public.alembic_version")).scalar_one() == "a3252c0f0001"
        catalog = inspect(connection)
        for model in (
            PriceWorkBusinessCommandReceipt, PriceWorkConfirmation, PriceWorkConfirmationLine, PriceWorkConfirmationPair,
            PriceWorkConfirmationWithdrawal, PriceWorkSelection, PriceWorkSourceInput, PriceWorkSourceRetirement,
            PriceWorkSourceRevision,
        ):
            table = model.__table__
            columns = catalog.get_columns(table.name, schema="public")
            assert {column["name"]: column["nullable"] for column in columns} == {
                column.name: column.nullable for column in table.columns
            }
            assert catalog.get_pk_constraint(table.name, schema="public")["constrained_columns"] == list(
                table.primary_key.columns.keys()
            )
            actual = {fk["name"]: (fk["constrained_columns"], fk["referred_columns"], fk["referred_table"],
                                   fk["options"].get("ondelete"), fk["options"].get("deferrable", False))
                      for fk in catalog.get_foreign_keys(table.name, schema="public")}
            expected = {fk.name: ([element.parent.name for element in fk.elements],
                                  [element.column.name for element in fk.elements], fk.referred_table.name,
                                  fk.ondelete, bool(fk.deferrable))
                        for fk in table.foreign_key_constraints}
            assert actual == expected
        for name in ("asset_review_command_receipts", "asset_workbench_command_receipts"):
            columns = {column["name"]: column["nullable"] for column in catalog.get_columns(name, schema="public")}
            assert all(columns[field] for field in (
                "invocation_epoch", "auth_session_id", "auth_incarnation_sha256", "invocation_binding", "audit_id"
            ))


def test_successor_ordinary_price_work_tables_remain_append_only(roles):
    _, app, fixture, observer = roles
    statements = ("UPDATE public.project_price_work_source_revisions SET source_version=2 WHERE false",
                  "DELETE FROM public.project_price_work_source_revisions WHERE false",
                  "TRUNCATE public.project_price_work_source_revisions")
    if app.url.username == "rt_a3_app":
        for statement in statements:
            with pytest.raises(DBAPIError) as denied, app.begin() as conn:
                conn.execute(text(statement))
            assert denied.value.orig.sqlstate == "42501"
        for candidate in (fixture, observer):
            with pytest.raises(DBAPIError) as denied, candidate.begin() as conn:
                conn.execute(text("SELECT id FROM public.project_price_work_source_revisions WHERE false"))
            assert denied.value.orig.sqlstate == "42501"
    with app.connect() as conn:
        conn.execute(text("SELECT id FROM public.project_price_work_source_revisions WHERE false")).all()
