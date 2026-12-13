"""Run the disposable SEC-001 PostgreSQL phases and reject incomplete pytest evidence."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

import psycopg
from psycopg import sql


BACKEND = Path(__file__).resolve().parents[2] / "backend"
SEC_FILES = [
    "tests/test_document_engine_tenant_postgresql.py",
    "tests/test_document_engine_migration_postgresql.py",
]
T1_FILES = {
    "tests/test_document_engine_api.py",
    "tests/test_document_engine_persistence.py",
    "tests/test_s5_acceptance.py",
}
SELECTOR = "tenant_route or secondary_reference or inconsistent_lineage or legacy_references"
MARKER = "VALORA SEC-001 disposable synthetic"
LABEL = "valora.sec001.fixture"
SEC_DATABASES = {"valora_sec001_stage1", "valora_sec001_migration", "valora_sec001_migration_owner"}
B1_LANES = {
    "a2": ("valora_rt_b1_a2_roundtrip", "a2252c0f0001", [
        "tests/test_rt_a2_cutover_postgresql.py",
        "tests/test_rt_a2_owner_compatibility_postgresql.py",
    ]),
    "a3": ("valora_rt_b1_a3_qualification", "a3252c0f0001", [
        "tests/test_rt_a3_migration_postgresql.py",
    ]),
    "candidate": ("valora_rt_b1_candidate", "b1252c0f0001", [
        "tests/test_rt_a_policy_foundation_postgresql.py",
        "tests/test_rt_a3_owner_recovery_postgresql.py",
        "tests/test_rt_a3_price_work_postgresql.py",
        "tests/test_rt_b1_group_trio_postgresql.py",
        "tests/test_rt_b1_v1_isolation.py",
    ]),
    "migration": ("valora_rt_b1_migration", "b1252c0f0001", [
        "tests/test_rt_b1_migration_postgresql.py",
    ]),
}
B1_ROLES = ("rt_b1_migrator", "rt_b1_app", "rt_b1_admission", "rt_b1_observer")
B1_MARKER = "VALORA-252-RT-B.1-GROUP-TRIO-FOUNDATION"
B1_OPPONENT = "rt_b1_q04_writer"
B1_OPPONENT_NODES = "supplier_handler or group_grant_insertion"
B1_ADMISSION = "project_supplier_group_admissions"
B1_FACTS = (
    "supplier_group_command_receipts", "project_supplier_group_revisions", "project_supplier_group_members",
    "project_supplier_group_snapshots", "project_supplier_group_slots",
)
A3_FACTS = """
    price_work_business_command_receipts project_price_work_confirmation_lines
    project_price_work_confirmation_pairs project_price_work_confirmation_withdrawals
    project_price_work_confirmations project_price_work_selections project_price_work_source_inputs
    project_price_work_source_retirements project_price_work_source_revisions
""".split()
A2_ADMISSION = "project_case_cutover_admissions"
A2_ADMISSION_READ = """
    alembic_version asset_line_decision_reversals asset_line_human_decisions
    asset_line_validation_generations asset_review_command_receipts asset_workbench_command_receipts
    audit_events brands column_mapping_decisions column_mapping_profile_usages currencies document_records
    import_source_artifacts inline_edit_drafts manufacturers ncc_selection_current_heads
    ncc_selection_revisions organization_profiles preliminary_analysis_snapshots
    preliminary_result_artifacts price_evidence_receipts project_asset_import_batches
    project_asset_import_staging_rows project_asset_lines project_asset_review_seals
    project_asset_workbench_confirmations project_asset_workbench_withdrawals
    project_case_cutover_admissions project_case_policy project_column_mapping_authorities
    project_official_intake_commits project_price_evidence_confirmations project_price_evidence_decisions
    project_price_evidence_sources project_price_evidence_withdrawals projects
    quotation_document_import_requests roles supplier_quote_facts supplier_quote_items
    supplier_quote_receipts suppliers undo_redo_stack_entries units user_roles user_sessions users
    validation_issues workbench_selections workbench_sessions workbook_structure_snapshots
""".split()
A2_APP_READ = """
    document_revision_current_heads document_revisions document_storage_candidates
    document_storage_execution_events document_storage_execution_intents document_storage_execution_states
    evidence_files price_work_command_receipts project_case_policy_journal quote_batches quote_lines
    storage_object_bindings user_action_logs
""".split()
A2_APP_APPEND = """
    asset_line_decision_reversals asset_line_human_decisions asset_line_validation_generations
    asset_review_command_receipts asset_workbench_command_receipts audit_events inline_edit_drafts
    price_work_command_receipts project_asset_workbench_confirmations project_asset_workbench_withdrawals
    project_case_policy_journal undo_redo_stack_entries
""".split()
APP_LOCK_COLUMNS = {
    "brands": "status",
    "currencies": "status",
    "import_source_artifacts": "state",
    "inline_edit_drafts": "base_row_version base_value draft_value status updated_at",
    "manufacturers": "status",
    "ncc_selection_current_heads": "selection_revision",
    "organization_profiles": "status",
    "project_asset_import_batches": "status",
    "project_asset_import_staging_rows": "validation_status",
    "project_asset_lines": "appraised_unit_price asset_name description review_status row_version updated_at validation_status",
    "project_case_policy": "current_journal_epoch epoch mode row_version updated_at",
    "project_column_mapping_authorities": "selection_revision",
    "projects": "row_version updated_at",
    "refresh_token_records": "consumed_at replaced_by_token_id reuse_detected_at revoked_at rotated_at status",
    "roles": "display_name",
    "suppliers": "status",
    "units": "status",
    "user_roles": "is_active",
    "user_sessions": "access_expires_at access_token_hash csrf_token_hash idle_expires_at last_seen_at revoked_at revoked_reason status",
    "users": "last_login_at",
    "validation_issues": "status",
    "workbench_sessions": "last_active_at row_version status updated_at",
}
REFRESH_COLUMNS = "consumed_at expires_at id issued_at parent_token_id replaced_by_token_id reuse_detected_at revoked_at rotated_at status token_family_id token_hash user_session_id"
OBSERVER_COLUMNS = {
    "user_action_logs": "action_payload action_type created_at id session_id target_id target_type user_id",
    "user_sessions": "absolute_expires_at access_expires_at id idle_expires_at last_seen_at organization_id revoked_at revoked_reason status user_id",
    "workbench_sessions": "id project_id row_version status updated_at user_id",
}
APP_LIFECYCLE_APPEND = {
    "user_action_logs": "action_payload action_type created_at id session_id target_id target_type user_id",
}


def run_tests(name, arguments, env, collect=False):
    destination = Path(env["RUNNER_TEMP"]) / "valora-sec001-results"
    destination.mkdir(exist_ok=True)
    report = destination / f"{name}.json"
    if report.exists():
        raise RuntimeError(f"Refusing to reuse pytest evidence: {name}")
    subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "_pytest", str(report), *arguments],
        cwd=BACKEND, env=env, check=True,
    )
    result = json.loads(report.read_text(encoding="utf-8"))
    nodes = result["collected"]
    if not nodes or len(nodes) != len(set(nodes)):
        raise RuntimeError(f"Empty or duplicate pytest collection: {name}")
    if any(row["outcome"] in {"failed", "skipped"} or row["xfail"]
           for row in result["reports"]):
        raise RuntimeError(f"Failed, skipped or expected-failure tests: {name}")
    if not collect:
        passed = [row["nodeid"] for row in result["reports"]
                  if row["when"] == "call" and row["outcome"] == "passed"]
        if (set(passed) != set(nodes) or len(passed) != len(nodes)
                or any(row["outcome"] in {"failed", "skipped"} or row["xfail"]
                       for row in result["reports"])):
            raise RuntimeError(f"Incomplete, failed or skipped tests: {name}")
    print(json.dumps({"phase": name, "collected": len(nodes),
                      "PASS": 0 if collect else len(nodes), "FAIL": 0, "SKIP": 0}), flush=True)
    return nodes


def pytest_child(report_path, arguments):
    import pytest

    class Evidence:
        def __init__(self):
            self.collected = []
            self.reports = []

        def pytest_collection_finish(self, session):
            self.collected = [item.nodeid for item in session.items]

        def pytest_collectreport(self, report):
            if report.failed or report.skipped:
                self.reports.append({"nodeid": report.nodeid, "when": "collect",
                                     "outcome": report.outcome, "xfail": False})

        def pytest_runtest_logreport(self, report):
            self.reports.append({
                "nodeid": report.nodeid, "when": report.when,
                "outcome": report.outcome, "xfail": bool(getattr(report, "wasxfail", False)),
            })

    evidence = Evidence()
    code = pytest.main(["-pno:cacheprovider", "-vv", "-rs", "--tb=short", *arguments],
                       plugins=[evidence])
    Path(report_path).write_text(json.dumps({
        "exit_code": int(code), "collected": evidence.collected, "reports": evidence.reports,
    }, indent=2) + "\n", encoding="utf-8")
    return int(code)


def regression():
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    isolated = SEC_FILES + [path for _, _, files in B1_LANES.values() for path in files]
    arguments = [f"--ignore={name}" for name in isolated]
    nodes = run_tests("regression", arguments, env)
    t1 = [node for node in nodes if node.split("::", 1)[0] in T1_FILES]
    if not t1:
        raise RuntimeError("Missing Document Engine compatibility tests")
    print(json.dumps({"phase": "T1", "PASS": len(t1), "FAIL": 0, "SKIP": 0}), flush=True)


def fixture_connection(*, expected_databases=frozenset()):
    container = os.environ["VALORA_SEC001_FIXTURE_CONTAINER"]
    if not re.fullmatch(r"[0-9a-f]{64}", container):
        raise RuntimeError("Expected the exact new disposable service container ID")
    info = json.loads(subprocess.check_output(
        ["docker", "inspect", container], text=True,
    ))[0]
    if (info["Id"] != container or not info["State"]["Running"]
            or info["Config"].get("Labels", {}).get(LABEL) != "true"
            or info["Config"]["Image"] != "postgres:16"):
        raise RuntimeError("SEC-001 fixture container identity does not match")
    internal_port = os.environ.get("VALORA_SEC001_FIXTURE_INTERNAL_PORT", "5432")
    if internal_port not in {"5432", "55432"}:
        raise RuntimeError("Unexpected disposable service port")
    expected_system = subprocess.check_output([
        "docker", "exec", container, "psql", "-X", "-U", "sec001_bootstrap",
        "-p", internal_port, "-d", "postgres", "-Atc",
        "SELECT system_identifier FROM pg_control_system()",
    ], text=True).strip()
    connection = psycopg.connect(
        host="127.0.0.1", port=55432, dbname="postgres", user="sec001_bootstrap",
        password="sec001_synthetic_bootstrap", autocommit=True,
    )
    try:
        version, system = connection.execute(
            "SELECT current_setting('server_version_num')::int, "
            "system_identifier::text FROM pg_control_system()"
        ).fetchone()
        if not 160000 <= version < 170000 or system != expected_system:
            raise RuntimeError("Loopback connection is not the verified PostgreSQL16 fixture")
        extra = connection.execute(
            "SELECT datname FROM pg_database "
            "WHERE datname NOT IN ('postgres', 'template0', 'template1')"
        ).fetchall()
        if {item[0] for item in extra} != expected_databases:
            raise RuntimeError("Disposable PostgreSQL database inventory differs from the required phase boundary")
        return connection
    except BaseException:
        connection.close()
        raise


def provision():
    app_password, migrator_password = secrets.token_hex(24), secrets.token_hex(24)
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for password in (app_password, migrator_password):
            print(f"::add-mask::{password}", flush=True)
    with fixture_connection() as connection:
        for role, password in (("sec001_app", app_password), ("sec001_migrator", migrator_password)):
            connection.execute(sql.SQL(
                "CREATE ROLE {} LOGIN PASSWORD {} "
                "NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE"
            ).format(sql.Identifier(role), sql.Literal(password)))
        for database in ("valora_sec001_stage1", "valora_sec001_migration",
                         "valora_sec001_migration_owner"):
            name = sql.Identifier(database)
            connection.execute(sql.SQL("CREATE DATABASE {} OWNER sec001_migrator").format(name))
            connection.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(name))
            connection.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(name, sql.Literal(MARKER)))
        connection.execute("GRANT CONNECT ON DATABASE valora_sec001_stage1 TO sec001_app")
    with psycopg.connect(
        host="127.0.0.1", port=55432, dbname="valora_sec001_stage1",
        user="sec001_migrator", password=migrator_password,
    ) as connection:
        connection.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        connection.execute("GRANT USAGE ON SCHEMA public TO sec001_app")
        connection.execute(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO sec001_app"
        )
        connection.execute(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO sec001_app"
        )
    return app_password, migrator_password


def grant_lane(cursor, revision):
    def apply(role, verb, tables, columns=None):
        keys = sql.SQL(", ").join(map(sql.Identifier, sorted(set(tables))))
        privilege = sql.SQL(verb)
        if columns is not None:
            privilege = sql.SQL("{} ({})").format(privilege, sql.SQL(", ").join(map(sql.Identifier, columns.split())))
        cursor.execute(sql.SQL("GRANT {} ON {} TO {}").format(privilege, keys, sql.Identifier(role)))

    _, app, admission, observer = B1_ROLES
    cursor.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
    cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(
        sql.SQL(", ").join(map(sql.Identifier, (app, admission, observer)))))
    apply(admission, "SELECT", A2_ADMISSION_READ)
    apply(admission, "INSERT", (A2_ADMISSION,))
    apply(admission, "UPDATE", ("projects",), "row_version")
    apply(app, "SELECT", A2_ADMISSION_READ + A2_APP_READ)
    apply(app, "INSERT", A2_APP_APPEND)
    apply(app, "DELETE", ("inline_edit_drafts",))
    for table, columns in APP_LOCK_COLUMNS.items():
        apply(app, "UPDATE", (table,), columns)
    apply(app, "SELECT", ("refresh_token_records",), REFRESH_COLUMNS)
    apply(app, "INSERT", ("refresh_token_records",), REFRESH_COLUMNS)
    for table, columns in APP_LIFECYCLE_APPEND.items():
        apply(app, "INSERT", (table,), columns)
    apply(observer, "SELECT", ("projects", A2_ADMISSION))
    apply(observer, "SELECT", ("refresh_token_records",), " ".join(
        column for column in REFRESH_COLUMNS.split() if column != "token_hash"
    ))
    for table, columns in OBSERVER_COLUMNS.items():
        apply(observer, "SELECT", (table,), columns)
    if revision != "a2252c0f0001":
        apply(app, "SELECT", A3_FACTS)
        apply(app, "INSERT", A3_FACTS)
    if revision == "b1252c0f0001":
        apply(app, "SELECT", (B1_ADMISSION, *B1_FACTS))
        apply(app, "INSERT", B1_FACTS)
        apply(admission, "SELECT", (B1_ADMISSION,))
        apply(admission, "INSERT", (B1_ADMISSION,))


@contextmanager
def b1_ci_opponent(env, database, owner_password):
    expected = SEC_DATABASES | {target[0] for target in B1_LANES.values()}
    container = env["VALORA_SEC001_FIXTURE_CONTAINER"]
    password = secrets.token_hex(24)
    print(f"::add-mask::{password}", flush=True)
    role = sql.Identifier(B1_OPPONENT)
    target = sql.Identifier(database)
    assert database == B1_LANES["candidate"][0]

    def read_hba():
        return subprocess.check_output(["docker", "exec", container, "sh", "-ec", 'cat "$PGDATA/pg_hba.conf"'])

    def write_hba(content):
        subprocess.run(["docker", "exec", "-i", container, "sh", "-ec", 'cat > "$PGDATA/pg_hba.conf"'],
                       input=content, check=True)

    def schema(grant):
        command, recipient = ("GRANT", "TO") if grant else ("REVOKE", "FROM")
        with psycopg.connect(host="127.0.0.1", port=55432, dbname=database, user=B1_ROLES[0], password=owner_password) as db:
            db.execute(sql.SQL("{} USAGE ON SCHEMA public {} {}").format(sql.SQL(command), sql.SQL(recipient), role))

    with fixture_connection(expected_databases=expected) as admin:
        original = read_hba()
        rules = (f"host {database} {B1_OPPONENT} all scram-sha-256\nhost all {B1_OPPONENT} all reject\n").encode("ascii")
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB "
                              "NOCREATEROLE NOREPLICATION").format(role, sql.Literal(password)))
        try:
            admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(target, role))
            schema(True)
            write_hba(rules + original)
            assert admin.execute("SELECT pg_reload_conf()").fetchone() == (True,)
            with psycopg.connect(host="127.0.0.1", port=55432, dbname=database, user=B1_OPPONENT, password=password) as db:
                assert db.execute("SELECT current_database(), current_user").fetchone() == (database, B1_OPPONENT)
            for forbidden in sorted((expected | {"postgres"}) - {database}):
                try:
                    with psycopg.connect(host="127.0.0.1", port=55432, dbname=forbidden, user=B1_OPPONENT,
                                         password=password, connect_timeout=5):
                        raise RuntimeError("B1 opponent connected to an unauthorized database")
                except psycopg.OperationalError as error:
                    if "rejects connection" not in str(error):
                        raise
            yield password
        finally:
            try:
                schema(False)
                admin.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM {}").format(target, role))
                admin.execute(sql.SQL("DROP ROLE {}").format(role))
            finally:
                write_hba(original)
                assert admin.execute("SELECT pg_reload_conf()").fetchone() == (True,)
            assert admin.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (B1_OPPONENT,)).fetchone() is None
            assert read_hba() == original


def run_b1_lanes(env):
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=BACKEND, text=True).strip()
    if os.environ.get("GITHUB_ACTIONS") != "true" or env["VALORA_EXPECTED_SOURCE_SHA"] != actual:
        raise RuntimeError("B1 CI fixture requires the genuine verified GitHub Actions source")
    passwords = {role: secrets.token_hex(24) for role in B1_ROLES}
    for password in passwords.values():
        print(f"::add-mask::{password}", flush=True)
    with fixture_connection(expected_databases=SEC_DATABASES) as connection:
        started, address, port = connection.execute(
            "SELECT pg_postmaster_start_time()::text, host(inet_server_addr()), inet_server_port()"
        ).fetchone()
        bindings = {"postmaster_start": started, "server_address": address, "server_port": port, "databases": {}}
        for role, password in passwords.items():
            connection.execute(sql.SQL(
                "CREATE ROLE {} LOGIN PASSWORD {} NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION"
            ).format(sql.Identifier(role), sql.Literal(password)))
        for database, _, _ in B1_LANES.values():
            identifier = sql.Identifier(database)
            marker = f"{B1_MARKER}/{database}/{secrets.token_hex(12)}"
            connection.execute(sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0").format(
                identifier, sql.Identifier(B1_ROLES[0])))
            connection.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(identifier))
            connection.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                identifier, sql.SQL(", ").join(map(sql.Identifier, B1_ROLES[1:]))))
            connection.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(identifier, sql.Literal(marker)))
            bindings["databases"][database] = {
                "oid": connection.execute("SELECT oid::int FROM pg_database WHERE datname=%s", (database,)).fetchone()[0],
                "marker": marker,
            }
    by_lane = {}
    for name, (database, revision, files) in B1_LANES.items():
        owner = B1_ROLES[0]
        settings = {**env, "VALORA_ENV": "test", "POSTGRES_DB": database, "POSTGRES_USER": owner,
                    "POSTGRES_PASSWORD": passwords[owner], "VALORA_RT_B1_LANE": name,
                    "VALORA_RT_B1_BINDINGS": json.dumps(bindings),
                    **{f"VALORA_{role.upper()}_PASSWORD": password for role, password in passwords.items()}}
        settings.pop("VALORA_SEC001_DISPOSABLE_PG", None)
        settings.pop("VALORA_SEC001_MIGRATOR_PASSWORD", None)
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", revision], cwd=BACKEND, env=settings, check=True)
        with psycopg.connect(host="127.0.0.1", port=55432, dbname=database, user=owner, password=passwords[owner]) as db:
            assert db.execute("SELECT version_num FROM public.alembic_version").fetchone() == (revision,)
            with db.cursor() as cursor:
                grant_lane(cursor, revision)
        if name == "candidate":
            with b1_ci_opponent(settings, database, passwords[owner]) as opponent:
                by_lane["opponent"] = run_tests("B1-opponent", [*files, "-k", B1_OPPONENT_NODES],
                    {**settings, "VALORA_RT_B1_WRITER_PASSWORD": opponent})
            by_lane[name] = run_tests(f"B1-{name}", [*files, "-k", f"not ({B1_OPPONENT_NODES})"], settings)
        else:
            by_lane[name] = run_tests(f"B1-{name}", files, settings)
    return by_lane


def security():
    app_password, migrator_password = provision()
    env = {
        **os.environ, "PYTHONDONTWRITEBYTECODE": "1",
        "POSTGRES_HOST": "127.0.0.1", "POSTGRES_PORT": "55432",
        "POSTGRES_DB": "valora_sec001_stage1", "POSTGRES_USER": "sec001_app",
        "POSTGRES_PASSWORD": app_password, "VALORA_SEC001_DISPOSABLE_PG": "1",
        "VALORA_SEC001_MIGRATOR_PASSWORD": migrator_password,
        "VALORA_ENV": "local", "BACKEND_CORS_ORIGINS": "http://localhost:5173",
    }
    env.pop("TEST_DATABASE_URL", None)
    migrator = {**env, "POSTGRES_USER": "sec001_migrator", "POSTGRES_PASSWORD": migrator_password}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "a3252c0f0001"],
                   cwd=BACKEND, env=migrator, check=True)
    with psycopg.connect(host="127.0.0.1", port=55432, dbname="valora_sec001_stage1",
                         user="sec001_migrator", password=migrator_password) as db:
        db.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE INSERT, UPDATE, DELETE ON TABLES FROM sec001_app")
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=migrator, check=True)
    with psycopg.connect(host="127.0.0.1", port=55432, dbname="valora_sec001_stage1",
                         user="sec001_migrator", password=migrator_password) as db:
        for relation in (B1_ADMISSION, *B1_FACTS):
            assert db.execute("SELECT has_table_privilege('sec001_app', %s, 'INSERT, UPDATE, DELETE, TRUNCATE')",
                              (relation,)).fetchone() == (False,)
    expected = run_tests("SEC-collection", ["--collect-only", *SEC_FILES], env, collect=True)
    t2 = run_tests("T2", ["-k", SELECTOR, SEC_FILES[0]], env)
    t3 = run_tests("T3", ["-k", f"not ({SELECTOR})", *SEC_FILES], env)
    if set(t2) & set(t3) or set(t2 + t3) != set(expected):
        raise RuntimeError("SEC-001 phase union differs from full security collection")
    for number in range(1, 18):
        for ownership in ("own", "foreign"):
            node = SEC_FILES[0] + f"::test_tenant_route[r{number:02d}-{ownership}]"
            if node not in t2:
                raise RuntimeError(f"Missing mandatory tenant route: {node}")
    destination = Path(env["RUNNER_TEMP"]) / "valora-sec001-results"
    regression_result = json.loads((destination / "regression.json").read_text(encoding="utf-8"))
    general = regression_result["collected"]
    b1 = run_b1_lanes(env)
    complete = run_tests("full-collection", ["--collect-only"], env, collect=True)
    union = general + expected + [node for nodes in b1.values() for node in nodes]
    if len(set(union)) != len(union) or set(union) != set(complete) or len(complete) < 2801:
        raise RuntimeError("Full backend collection differs from executed phase union")
    summary = {
        "backend_unique_PASS": len(complete), "FAIL": 0, "SKIP": 0,
        "T2_PASS": len(t2), "T3_PASS": len(t3), "tenant_route_nodes": 34,
        "PostgreSQL": 16, "app_role": "sec001_app", "migrator_role": "sec001_migrator",
        "B1_lanes": {name: len(nodes) for name, nodes in b1.items()},
    }
    (destination / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    os.chdir(BACKEND)
    if sys.argv[1] == "_pytest":
        raise SystemExit(pytest_child(sys.argv[2], sys.argv[3:]))
    if sys.argv[1] == "regression":
        regression()
    elif sys.argv[1] == "security":
        security()
    else:
        raise SystemExit("Expected regression or security")
