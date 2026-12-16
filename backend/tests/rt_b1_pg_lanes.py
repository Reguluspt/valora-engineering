"""Identity checks and connections for B1's four authorized PostgreSQL lanes."""

from contextlib import contextmanager
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import subprocess

from psycopg import sql
from sqlalchemy import create_engine, event, text
from sqlalchemy.pool import NullPool


B1 = "b1252c0f0001"
A3 = "a3252c0f0001"
A2 = "a2252c0f0001"
LANES = {
    "candidate": ("valora_rt_b1_candidate", B1),
    "a2": ("valora_rt_b1_a2_roundtrip", A2),
    "a3": ("valora_rt_b1_a3_qualification", A3),
    "migration": ("valora_rt_b1_migration", B1),
}
ROLES = ("rt_b1_migrator", "rt_b1_app", "rt_b1_admission", "rt_b1_observer")
ENV = "VALORA_RT_B1_LANE"
SOURCE = Path(__file__).resolve().parents[2]
MARKER = "VALORA-252-RT-B.1-GROUP-TRIO-FOUNDATION"
WRITER = "rt_b1_q04_writer"
B2_PREDECESSOR_RESOURCE = "B2_F_LOCAL"
SUPPLIER_COLUMNS = ("id created_at updated_at row_version organization_id legal_name display_name tax_code address "
                    "province_id contact_name contact_phone contact_email reliability_score status "
                    "merged_into_supplier_id created_by updated_by")
AUDIT_APPEND = "id created_at organization_id actor_user_id command_name event_name entity_type entity_id correlation_id payload"


def lane():
    value = os.environ.get(ENV)
    if value is not None:
        assert value in LANES
    return value


def _local_endpoint_port(registry, trusted_host, trusted_port):
    port = registry["port"]
    assert type(port) is int and 45419 <= port <= 45429
    assert port == trusted_port == registry["server_port"]
    assert registry["host"] == registry["server_address"] == trusted_host == "127.0.0.1"
    assert registry["system_identifier"] == "7718337403190853616"
    return port


@lru_cache(maxsize=1)
def _bindings():
    if os.environ.get("GITHUB_ACTIONS") == "true":
        assert os.environ.get("CI") == "true"
        assert re.fullmatch(r"[0-9a-f]{40}", os.environ["VALORA_EXPECTED_SOURCE_SHA"])
        assert subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=SOURCE, text=True).strip() == os.environ[
            "VALORA_EXPECTED_SOURCE_SHA"
        ]
        return json.loads(os.environ["VALORA_RT_B1_BINDINGS"]), 55432

    if _uses_b2_predecessors():
        from tests.rt_b2_pg_lanes import bindings

        return bindings()

    root = Path(os.environ["LOCALAPPDATA"]).resolve() / "VALORA_252_RT_B1_GROUP_TRIO"
    assert SOURCE == root / "worktree"
    from b1_resources import HOST, PORT, ROOT, control_id, verify_listener

    assert ROOT == root
    registry = json.loads((root / "run" / "b1-live-bindings.json").read_text(encoding="utf-8"))
    port = _local_endpoint_port(registry, HOST, PORT)
    assert registry["pid"] == verify_listener()
    control_id()
    return registry, port


def _uses_b2_predecessors():
    return (os.environ.get("GITHUB_ACTIONS") != "true"
            and os.environ.get("VALORA_RT_B1_RESOURCE") == B2_PREDECESSOR_RESOURCE)


def bootstrap_role(family):
    if os.environ.get("GITHUB_ACTIONS") == "true":
        return "sec001_bootstrap"
    if _uses_b2_predecessors():
        assert family == "rt_b1"
        _bindings()
        return "rt_b2_bootstrap"
    return f"{family}_bootstrap"


def _lane_database(wanted):
    database, revision = LANES[wanted]
    if _uses_b2_predecessors():
        from tests.rt_b2_pg_lanes import PREDECESSORS

        database = PREDECESSORS[wanted]
    return database, revision


def _passwords():
    if os.environ.get("GITHUB_ACTIONS") == "true":
        return {role: os.environ[f"VALORA_{role.upper()}_PASSWORD"] for role in ROLES}
    if _uses_b2_predecessors():
        from tests.rt_b2_pg_lanes import local_passwords

        passwords = local_passwords()
        return {role: passwords[role] for role in ROLES}
    return json.loads((SOURCE.parent / "credentials" / "cluster.json").read_text(encoding="utf-8"))


def _verify(dbapi, registry, port, database, role, revision):
    if _uses_b2_predecessors():
        from tests.rt_b2_pg_lanes import PREDECESSORS, verify_connection

        assert database in PREDECESSORS.values()
        assert role in ROLES or (role == WRITER and database == PREDECESSORS["candidate"])
        verify_connection(dbapi, registry, port, database, role, revision)
        return
    with dbapi.cursor() as cursor:
        cursor.execute("""SELECT current_database(), current_user, session_user, host(inet_server_addr()),
               inet_server_port(), oid, shobj_description(oid, 'pg_database'), pg_postmaster_start_time()::text,
               current_setting('server_version_num')::int FROM pg_database WHERE datname=current_database()""")
        facts = cursor.fetchone()
        record = registry["databases"][database]
        assert record["marker"].startswith(f"{MARKER}/{database}/")
        assert facts[:8] == (database, role, role, registry.get("server_address", "127.0.0.1"),
                             registry.get("server_port", port), record["oid"], record["marker"],
                             registry["postmaster_start"])
        assert 160000 <= facts[8] < 170000
        cursor.execute("""SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolreplication,
            EXISTS (SELECT 1 FROM pg_auth_members WHERE member=oid) FROM pg_roles WHERE rolname=current_user""")
        assert cursor.fetchone() == (False, False, False, False, False, False)
        if revision is not None and role != "rt_b1_observer":
            cursor.execute("SELECT version_num FROM public.alembic_version")
            assert cursor.fetchall() == [(revision,)]
    dbapi.rollback()


def guarded_engine(base, wanted, *, role=None, revision=None):
    from sqlalchemy.engine import URL

    database, expected = _lane_database(wanted)
    registry, port = _bindings()
    role = role or ROLES[0]
    assert role in ROLES and lane() == wanted
    assert (base.url.host, base.url.port, base.url.database, base.url.username) == ("127.0.0.1", port, database, ROLES[0])
    passwords = _passwords()
    assert base.url.password == passwords[ROLES[0]]
    url = URL.create("postgresql+psycopg", host="127.0.0.1", port=port, database=database, username=role,
                     password=passwords[role])
    target = create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": 5})

    @event.listens_for(target, "checkout")
    def audit_connection(dbapi, _record, _proxy):
        _verify(dbapi, registry, port, database, role, revision or expected)

    return target


def check_base(engine):
    requested = lane()
    registry, port = _bindings()
    database, revision = _lane_database(requested)
    url = engine.url
    assert (url.host, url.port, url.database, url.username, url.password) == (
        "127.0.0.1", port, database, ROLES[0], _passwords()[ROLES[0]],
    )
    with engine.connect() as connection:
        _verify(connection.connection.driver_connection, registry, port, database, url.username, revision)
    return requested, revision


def roles_for(base):
    requested, revision = check_base(base)
    engines = tuple(guarded_engine(base, requested, role=role, revision=revision) for role in ROLES)
    try:
        identities = []
        for target, role in zip(engines, ROLES, strict=True):
            with target.connect() as connection:
                identities.append(connection.execute(text("SELECT current_user, session_user, pg_backend_pid()")).one())
                assert identities[-1][:2] == (role, role)
        assert len({pid for _, _, pid in identities}) == len(ROLES)
        return engines
    except BaseException:
        for target in engines:
            target.dispose()
        raise


@contextmanager
def supplier_writer(case, operation):
    assert lane() == "candidate"
    base = case["migrator"]
    registry, port = _bindings()
    database, revision = _lane_database("candidate")
    related = [("suppliers", "SELECT", SUPPLIER_COLUMNS), ("audit_events", "INSERT", AUDIT_APPEND)]
    privileges = {
        "create": related + [("suppliers", "INSERT", SUPPLIER_COLUMNS)],
        "deactivate": related + [("suppliers", "UPDATE", "status updated_at row_version")],
        "display": related + [("suppliers", "UPDATE", "display_name reliability_score updated_at row_version")],
        "merge": related + [("suppliers", "UPDATE", "status merged_into_supplier_id updated_at row_version"),
                  ("supplier_aliases", "INSERT", "id supplier_id alias_name source_project_id confidence_score created_at"),
                  ("supplier_aliases", "SELECT", "id supplier_id alias_name confidence_score")],
        "grant": [("user_roles", "INSERT", "id user_id role_id assigned_at is_active")],
    }[operation]

    def set_grants(grant):
        with base.begin() as db:
            verb, direction = ("GRANT", "TO") if grant else ("REVOKE", "FROM")
            for table, privilege, columns in privileges:
                statement = sql.SQL("{} {} ({}) ON TABLE {} {} {}").format(
                    sql.SQL(verb), sql.SQL(privilege), sql.SQL(", ").join(map(sql.Identifier, columns.split())),
                    sql.Identifier("public", table), sql.SQL(direction), sql.Identifier(WRITER),
                )
                db.exec_driver_sql(statement.as_string())

    password = os.environ["VALORA_RT_B1_WRITER_PASSWORD"]
    writer = create_engine(base.url.set(username=WRITER, password=password), poolclass=NullPool,
                           connect_args={"options": "-c lock_timeout=3s -c statement_timeout=20s", "connect_timeout": 5})

    @event.listens_for(writer, "checkout")
    def audit(dbapi, _record, _proxy):
        _verify(dbapi, registry, port, database, WRITER, None)
        with dbapi.cursor() as cursor:
            cursor.execute("SELECT current_setting('lock_timeout'), current_setting('statement_timeout')")
            assert cursor.fetchone() == ("3s", "20s")
        dbapi.rollback()

    assert revision == B1
    set_grants(True)
    try:
        with writer.connect() as db:
            assert db.exec_driver_sql("SELECT has_table_privilege(current_user,'suppliers','DELETE,TRUNCATE'), "
                "has_column_privilege(current_user,'suppliers','tax_code','UPDATE'), "
                "has_column_privilege(current_user,'suppliers','organization_id','UPDATE')").one() == (False, False, False)
        yield writer
    finally:
        writer.dispose()
        set_grants(False)
