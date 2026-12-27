"""Run the disposable SEC-001 PostgreSQL phases and reject incomplete pytest evidence."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tarfile

import psycopg
from psycopg import sql


BACKEND = Path(__file__).resolve().parents[2] / "backend"
SHARD_PLAN = Path(__file__).with_name("ci-light") / "backend_shard_plan.json"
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
B2_LANES = {
    "candidate": ("valora_rt_b2_candidate", [
        "tests/test_rt_b2_history_postgresql.py", "tests/test_rt_b2_nccq_postgresql.py", "tests/test_rt_b2_nccq_transport.py",
    ]),
    "migration": ("valora_rt_b2_migration", ["tests/test_rt_b2_migration_postgresql.py"]),
}
B2_HEAD = "b2252c0f0001"
B2_CERTIFIED_BASELINE = "c732b50e991db9b373eb4c00b2582a47db72ec26"
B2_FIRST_CANDIDATE = "af1373a847095d8859791cb2878a74105771b444"
B2_ROLES = ("rt_b2_migrator", "rt_b2_app", "rt_b2_admission", "rt_b2_observer")
B2_MARKER = "VALORA-252-RT-B.2-NCCQ-PREPARATION"
B2_OPPONENT = "rt_b2_opponent"
B2_OPPONENT_NODE = "test_project_lock_serializes_nccq_opponent"
RT_C_CASES = (3, 150)
RT_C_ROLE_KINDS = ("migrator", "app", "admission", "observer")
RT_C_FILE = "tests/test_rt_c_exchange_postgresql.py"
B07_FILE = "tests/test_b07_postgresql.py"
B07_REQUIRED_NODES = {
    f"{B07_FILE}::test_b07[{version}-{size}]"
    for version in (1, 3)
    for size in RT_C_CASES
}
RT_C_REQUIRED_NODES = {
    f"{RT_C_FILE}::{test}[{size}]"
    for size in RT_C_CASES
    for test in ("test_exchange_exact_candidate_and_single_return", "test_v3_three_slots")
}
B2_ADMISSION = "project_nccq_admissions"
B2_FACTS = (
    "nccq_historical_results", "nccq_historical_reuse_versions", "nccq_history_command_receipts",
    "project_nccq_reuse_handoffs", "project_nccq_reuse_handoff_items", "project_nccq_proposal_revisions",
    "project_nccq_proposal_cells", "nccq_proposal_command_receipts",
)
B2_SOURCE_READ = """
    customers canonical_assets asset_variants technical_specifications technical_specification_versions
    raw_asset_observations asset_identity_decisions learning_feedback_events dossier_bundles dossier_source_files
    dossier_extraction_snapshots dossier_extracted_tables dossier_extracted_rows dossier_alignment_runs dossier_row_alignments
    knowledge_versions knowledge_lineage
""".split()
B2_OWNER_APPEND = """
    raw_asset_observations asset_identity_decisions learning_feedback_events knowledge_versions knowledge_lineage
    tenant_boundary_checks security_events security_audit_logs
""".split()
B2_LOCK_COLUMNS = {
    "customers": "row_version", "canonical_assets": "row_version", "asset_variants": "row_version",
    "technical_specification_versions": "row_version", "raw_asset_observations": "updated_at", "dossier_bundles": "updated_at",
    "dossier_source_files": "updated_at", "dossier_row_alignments": "reviewed_at", "document_revision_current_heads": "document_revision",
}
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


def run_tests(name, arguments, env, collect=False, *, backend=BACKEND):
    destination = Path(env["RUNNER_TEMP"]) / "valora-sec001-results"
    destination.mkdir(exist_ok=True)
    report = destination / f"{name}.json"
    if report.exists():
        raise RuntimeError(f"Refusing to reuse pytest evidence: {name}")
    subprocess.run(
        [sys.executable, str(backend.parent / ".github" / "scripts" / "sec001_pg_fixture.py"), "_pytest", str(report), *arguments],
        cwd=backend, env=env, check=True,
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
            row = {
                "nodeid": report.nodeid, "when": report.when,
                "outcome": report.outcome, "xfail": bool(getattr(report, "wasxfail", False)),
            }
            if report.when == "call":
                for key, value in report.user_properties:
                    if key == "rt_b2_chromium":
                        row[key] = value
            self.reports.append(row)

    evidence = Evidence()
    code = pytest.main(["-pno:cacheprovider", "-vv", "-rs", "--tb=short", *arguments],
                       plugins=[evidence])
    Path(report_path).write_text(json.dumps({
        "exit_code": int(code), "collected": evidence.collected, "reports": evidence.reports,
    }, indent=2) + "\n", encoding="utf-8")
    return int(code)


def regression(shard=None):
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    isolated = SEC_FILES + [path for _, _, files in B1_LANES.values() for path in files]
    isolated += [path for _, files in B2_LANES.values() for path in files]
    arguments = [f"--ignore={name}" for name in isolated]
    if shard is not None:
        manifest = json.loads(SHARD_PLAN.read_text(encoding="utf-8"))
        first = [path for path in manifest["regression_a"]
                 if path not in isolated and (BACKEND / path).is_file()]
        if shard == "a":
            if not first:
                raise RuntimeError("Regression shard A has no test modules")
            arguments.extend(first)
        else:
            arguments.extend(f"--ignore={name}" for name in first)
    includes_rt_c = (
        shard is None or (RT_C_FILE in first if shard == "a" else RT_C_FILE not in first)
    )
    includes_b07 = shard is None or (B07_FILE in first if shard == "a" else B07_FILE not in first)
    if includes_b07 != includes_rt_c:
        raise RuntimeError("B07 and RT-C require the same isolated regression shard")
    if env.get("GITHUB_ACTIONS") == "true" and includes_rt_c:
        env.update(provision_rt_c_ci(env))
    nodes = run_tests("regression", arguments, env)
    if includes_b07 and not B07_REQUIRED_NODES <= set(nodes):
        raise RuntimeError("Regression evidence is missing mandatory B07 size or pilot nodes")
    if includes_rt_c and not RT_C_REQUIRED_NODES <= set(nodes):
        raise RuntimeError("Regression evidence is missing mandatory RT-C size or pilot nodes")
    t1 = [node for node in nodes if node.split("::", 1)[0] in T1_FILES]
    if shard is None and not t1:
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


def grant_lane(cursor, revision, *, roles=B1_ROLES):
    def apply(role, verb, tables, columns=None):
        keys = sql.SQL(", ").join(map(sql.Identifier, sorted(set(tables))))
        privilege = sql.SQL(verb)
        if columns is not None:
            privilege = sql.SQL("{} ({})").format(privilege, sql.SQL(", ").join(map(sql.Identifier, columns.split())))
        cursor.execute(sql.SQL("GRANT {} ON {} TO {}").format(privilege, keys, sql.Identifier(role)))

    _, app, admission, observer = roles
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


def grant_b2_candidate(cursor, *, roles=B2_ROLES):
    def apply(role, verb, tables, columns=()):
        names = sql.SQL(", ").join(sql.Identifier("public", name) for name in tables)
        privilege = sql.SQL(verb)
        if columns:
            privilege = sql.SQL("{} ({})").format(privilege, sql.SQL(", ").join(map(sql.Identifier, columns)))
        cursor.execute(sql.SQL("GRANT {} ON {} TO {}").format(privilege, names, sql.Identifier(role)))

    _, app, admission, observer = roles
    apply(app, "SELECT", (B2_ADMISSION, *B2_FACTS, *B2_SOURCE_READ))
    apply(app, "INSERT", (*B2_FACTS, *B2_OWNER_APPEND))
    apply(app, "UPDATE", ("knowledge_versions",), ("status", "updated_at"))
    for table, column in B2_LOCK_COLUMNS.items():
        apply(app, "UPDATE", (table,), (column,))
    apply(admission, "SELECT", (B2_ADMISSION, "project_case_policy_journal"))
    apply(admission, "INSERT", (B2_ADMISSION,))
    apply(observer, "SELECT", (B2_ADMISSION, *B2_FACTS, "knowledge_versions", "knowledge_lineage"))
    apply(observer, "SELECT", ("audit_events",), ("id", "organization_id", "actor_user_id", "entity_id", "event_name", "command_name", "created_at"))


def provision_rt_c_ci(env):
    """Create both dedicated databases on the verified disposable regression service."""
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=BACKEND, text=True).strip()
    if (env.get("GITHUB_ACTIONS") != "true" or env.get("CI") != "true"
            or env.get("GITHUB_REPOSITORY") != "Reguluspt/valora-engineering"
            or env.get("VALORA_EXPECTED_SOURCE_SHA") != head
            or (env.get("POSTGRES_HOST"), env.get("POSTGRES_PORT"), env.get("POSTGRES_DB"),
                env.get("POSTGRES_USER")) != ("localhost", "5432", "valora", "valora")):
        raise RuntimeError("RT-C requires the exact source and disposable regression service")
    browser = Path(env["VALORA_NCCQ_CHROMIUM"])
    if not browser.is_absolute() or not browser.is_file():
        raise RuntimeError("RT-C requires the preflighted Chromium binary")
    containers = subprocess.check_output([
        "docker", "ps", "--no-trunc", "--filter", "ancestor=postgres:16", "--filter", "publish=5432", "--format", "{{.ID}}",
    ], text=True).splitlines()
    if len(containers) != 1 or not re.fullmatch(r"[0-9a-f]{64}", containers[0]):
        raise RuntimeError("Expected one disposable regression PostgreSQL16 service")
    system = subprocess.check_output([
        "docker", "exec", containers[0], "psql", "-X", "-U", "valora", "-d", "valora", "-Atc",
        "SELECT system_identifier FROM pg_control_system()",
    ], text=True).strip()
    if not system.isdecimal():
        raise RuntimeError("Missing regression PostgreSQL system identity")
    assets = build_b07_assets(env)
    pairs = provision_exchange_pairs(env, system, browser, port=5432, bootstrap_database="valora")
    return {**pairs, "VALORA_NCCQ_ASSETS": str(assets)}


def build_b07_assets(env):
    """Build the isolated browser entry before generating database credentials."""
    frontend = BACKEND.parent / "frontend"
    assets = Path(env["RUNNER_TEMP"]).resolve(strict=True) / "valora-b07-nccq"
    assets.mkdir()
    build_env = {k: env[k] for k in ("PATH", "HOME", "CI", "RUNNER_TEMP", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
                                     "TEMP", "TMP", "USERPROFILE", "LOCALAPPDATA", "APPDATA") if k in env}
    subprocess.run(["npm.cmd" if os.name == "nt" else "npm", "ci"], cwd=frontend, env=build_env, check=True)
    subprocess.run(["node", "node_modules/vite/bin/vite.js", "build", "--config",
                    "tests/nccq/vite.config.ts", "--outDir", str(assets)], cwd=frontend, env=build_env, check=True)
    if not (assets / "index.html").is_file():
        raise RuntimeError("Missing isolated B07 browser entry")
    return assets


def provision_exchange_pairs(env, system, browser, *, port, bootstrap_database):
    options = dict(port=port, bootstrap_database=bootstrap_database)
    rt_c = provision_rt_c_databases(env, system, browser, **options)
    b07 = provision_rt_c_databases(env, system, browser, b07=True, **options)
    return {**rt_c, **b07}


def provision_rt_c_databases(env, system, browser, *, port, bootstrap_database, b07=False):
    """Bind each size to an independent database and role set on a verified service.

    The caller supplies the system identifier obtained from the disposable server,
    never from a client or a test parameter. The hosted caller verifies Docker and
    the CI source first; the local proof uses its separately initialized cluster.
    """
    if not system.isdecimal() or not 1024 < port <= 65535 or bootstrap_database not in {"postgres", "valora"}:
        raise RuntimeError("Invalid RT-C disposable service binding")
    hosted = env.get("GITHUB_ACTIONS") == "true"
    prefix = "b07" if b07 else "rt_c"
    marker_name = "B07" if b07 else "RT-C-THREE-SLOTS"
    location = dict(host="127.0.0.1", port=port, connect_timeout=5)
    bindings = {}
    credentials = {}
    with psycopg.connect(**location, user="valora", dbname=bootstrap_database, password=env["POSTGRES_PASSWORD"],
                         autocommit=True) as admin:
        observed, major, fsync, address, observed_port, started = admin.execute("""
            SELECT system_identifier::text, current_setting('server_version_num')::int / 10000,
                   current_setting('fsync'), host(inet_server_addr()), inet_server_port(), pg_postmaster_start_time()::text
            FROM pg_control_system()
        """).fetchone()
        # The client connects through 127.0.0.1. Hosted PostgreSQL sees the
        # container-side address, which each test connection verifies separately.
        if ((observed, major, fsync, observed_port) != (system, 16, "on", port)
                or not address or (not hosted and address != "127.0.0.1")):
            raise RuntimeError("Loopback is not the verified regression PostgreSQL16 service")
        for size in RT_C_CASES:
            database_name = f"valora_{prefix}_synthetic_{size}"
            roles = tuple(f"{prefix}_{size}_{kind}" for kind in RT_C_ROLE_KINDS)
            for role in roles:
                password = secrets.token_hex(24)
                credentials[f"VALORA_{role.upper()}_PASSWORD"] = password
                if hosted:
                    print(f"::add-mask::{password}", flush=True)
                admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB "
                                      "NOCREATEROLE NOREPLICATION").format(sql.Identifier(role), sql.Literal(password)))
            database = sql.Identifier(database_name)
            admin.execute(sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0").format(database, sql.Identifier(roles[0])))
            admin.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(database))
            admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                database, sql.SQL(", ").join(map(sql.Identifier, roles[1:]))))
            marker = f"VALORA-252-{marker_name}/SYNTHETIC-ONLY/{system}/{size}"
            admin.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(database, sql.Literal(marker)))
            oid, = admin.execute("SELECT oid::int FROM pg_database WHERE datname=%s", (database_name,)).fetchone()
            bindings[str(size)] = dict(database=database_name, system=system, marker=marker, address=address,
                                       port=port, started=started, oid=oid, line_count=size)
        for size in RT_C_CASES:
            for kind in RT_C_ROLE_KINDS:
                for other_size in RT_C_CASES:
                    allowed, = admin.execute("SELECT has_database_privilege(%s, %s, 'CONNECT')",
                                             (f"{prefix}_{size}_{kind}", bindings[str(other_size)]["database"])).fetchone()
                    if allowed != (size == other_size):
                        raise RuntimeError("RT-C database role isolation failed")

    for size in RT_C_CASES:
        database_name = bindings[str(size)]["database"]
        roles = tuple(f"{prefix}_{size}_{kind}" for kind in RT_C_ROLE_KINDS)
        owner, app, *_ = roles
        password = credentials[f"VALORA_{owner.upper()}_PASSWORD"]
        migration = {**env, "POSTGRES_HOST": "127.0.0.1", "POSTGRES_PORT": str(port), "POSTGRES_DB": database_name,
                     "POSTGRES_USER": owner, "POSTGRES_PASSWORD": password}
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", B2_HEAD], env=migration, cwd=BACKEND, check=True)
        if b07:
            subprocess.run([sys.executable, "-m", "alembic", "upgrade", "b2252c0f0002"],
                           env=migration, cwd=BACKEND, check=True)
        with psycopg.connect(**location, user=owner, dbname=database_name, password=password) as db:
            with db.cursor() as cursor:
                grant_lane(cursor, "b1252c0f0001", roles=roles)
                grant_b2_candidate(cursor, roles=roles)
                app_role = sql.Identifier(app)
                cursor.execute(sql.SQL("""
                    GRANT SELECT, INSERT ON document_records, document_revisions, document_revision_current_heads,
                        document_storage_execution_intents, document_storage_candidates, document_storage_execution_states,
                        document_storage_execution_events, storage_object_bindings TO {}
                """).format(app_role))
                cursor.execute(sql.SQL("GRANT UPDATE (title) ON document_records TO {}").format(app_role))
                cursor.execute(sql.SQL(
                    "GRANT UPDATE ON document_storage_execution_states, document_revision_current_heads TO {}"
                ).format(app_role))
                if b07:
                    cursor.execute(sql.SQL(
                        "GRANT SELECT, INSERT ON b07_reference_set, b07_reference_item TO {}"
                    ).format(app_role))
                    for table in ("b07_reference_set", "b07_reference_item"):
                        cursor.execute("SELECT has_table_privilege(%s, %s, 'UPDATE,DELETE,TRUNCATE')", (app, table))
                        if cursor.fetchone()[0]:
                            raise RuntimeError("Unexpected B07 mutation privilege")
    mode = "CI" if hosted else "LOCAL"
    key = f"VALORA_{prefix.upper()}_{mode}_BINDINGS"
    return {key: json.dumps(bindings), "VALORA_RT_C_CHROMIUM": str(browser), **credentials}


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


def run_b1_lanes(env, *, shard=None):
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=BACKEND, text=True).strip()
    if os.environ.get("GITHUB_ACTIONS") != "true" or env["VALORA_EXPECTED_SOURCE_SHA"] != actual:
        raise RuntimeError("B1 CI fixture requires the genuine verified GitHub Actions source")
    if shard is not None:
        first = set(json.loads(SHARD_PLAN.read_text(encoding="utf-8"))["b1_candidate_a"])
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
        if shard == "a" and name != "candidate":
            continue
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
            if shard != "a":
                with b1_ci_opponent(settings, database, passwords[owner]) as opponent:
                    by_lane["opponent"] = run_tests("B1-opponent", [*files, "-k", B1_OPPONENT_NODES],
                        {**settings, "VALORA_RT_B1_WRITER_PASSWORD": opponent})
            candidate_files = files if shard is None else [file for file in files if (file in first) == (shard == "a")]
            if not candidate_files:
                raise RuntimeError("B1 candidate shard has no test modules")
            by_lane[name] = run_tests(f"B1-{name}", [*candidate_files, "-k", f"not ({B1_OPPONENT_NODES})"], settings)
        else:
            by_lane[name] = run_tests(f"B1-{name}", files, settings)
    return by_lane


@contextmanager
def b2_ci_opponent(env, owner_password, expected):
    database = B2_LANES["candidate"][0]
    container = env["VALORA_SEC001_FIXTURE_CONTAINER"]
    password = secrets.token_hex(24)
    print(f"::add-mask::{password}", flush=True)
    role, target = sql.Identifier(B2_OPPONENT), sql.Identifier(database)

    def hba(content=None):
        if content is None:
            return subprocess.check_output(["docker", "exec", container, "sh", "-ec", 'cat "$PGDATA/pg_hba.conf"'])
        subprocess.run(["docker", "exec", "-i", container, "sh", "-ec", 'cat > "$PGDATA/pg_hba.conf"'], input=content, check=True)

    @contextmanager
    def owner():
        with psycopg.connect(host="127.0.0.1", port=55432, dbname=database, user=B2_ROLES[0], password=owner_password) as db:
            yield db

    with fixture_connection(expected_databases=expected) as admin:
        original = hba()
        rules = (f"host {database} {B2_OPPONENT} all scram-sha-256\nhost all {B2_OPPONENT} all reject\n").encode("ascii")
        admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB "
                              "NOCREATEROLE NOREPLICATION").format(role, sql.Literal(password)))
        try:
            admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(target, role))
            with owner() as db:
                db.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(role))
                db.execute(sql.SQL("GRANT SELECT (id,organization_id,row_version), UPDATE (row_version) ON public.projects TO {}").format(role))
            hba(rules + original)
            assert admin.execute("SELECT pg_reload_conf()").fetchone() == (True,)
            for forbidden in sorted((expected | {"postgres"}) - {database}):
                try:
                    with psycopg.connect(host="127.0.0.1", port=55432, dbname=forbidden, user=B2_OPPONENT,
                                         password=password, connect_timeout=5):
                        raise RuntimeError("RT-B.2 opponent connected outside its candidate database")
                except psycopg.OperationalError as error:
                    if "rejects connection" not in str(error):
                        raise
            yield password
        finally:
            try:
                with owner() as db:
                    db.execute(sql.SQL("REVOKE SELECT (id,organization_id,row_version), UPDATE (row_version) ON public.projects FROM {}").format(role))
                    db.execute(sql.SQL("REVOKE USAGE ON SCHEMA public FROM {}").format(role))
                admin.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM {}").format(target, role))
                admin.execute(sql.SQL("DROP ROLE {}").format(role))
            finally:
                hba(original)
                assert admin.execute("SELECT pg_reload_conf()").fetchone() == (True,)
            assert admin.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (B2_OPPONENT,)).fetchone() is None
            assert hba() == original


def run_b2_lanes(env):
    actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=BACKEND, text=True).strip()
    if os.environ.get("GITHUB_ACTIONS") != "true" or env["VALORA_EXPECTED_SOURCE_SHA"] != actual:
        raise RuntimeError("B2 CI fixture requires the genuine verified GitHub Actions source")
    predecessor = SEC_DATABASES | {database for database, _, _ in B1_LANES.values()}
    expected = predecessor | {database for database, _ in B2_LANES.values()}
    passwords = {role: secrets.token_hex(24) for role in B2_ROLES}
    for password in passwords.values():
        print(f"::add-mask::{password}", flush=True)
    owner = B2_ROLES[0]
    with fixture_connection(expected_databases=predecessor) as admin:
        started, address, port, system = admin.execute("SELECT pg_postmaster_start_time()::text, host(inet_server_addr()), "
            "inet_server_port(), system_identifier::text FROM pg_control_system()").fetchone()
        bindings = {"postmaster_start": started, "server_address": address, "server_port": port, "system_identifier": system, "databases": {}}
        for role, password in passwords.items():
            admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} NOINHERIT NOSUPERUSER NOBYPASSRLS NOCREATEDB "
                                  "NOCREATEROLE NOREPLICATION").format(sql.Identifier(role), sql.Literal(password)))
        for database, _ in B2_LANES.values():
            name = sql.Identifier(database)
            marker = f"{B2_MARKER}/{database}/{system}"
            admin.execute(sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0").format(name, sql.Identifier(owner)))
            admin.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(name))
            if database == B2_LANES["candidate"][0]:
                admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(name, sql.SQL(", ").join(map(sql.Identifier, B2_ROLES[1:]))))
            admin.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(name, sql.Literal(marker)))
            oid = admin.execute("SELECT oid::int FROM pg_database WHERE datname=%s", (database,)).fetchone()[0]
            bindings["databases"][database] = {"oid": oid, "marker": marker}

    cases = {}
    for lane, (database, files) in B2_LANES.items():
        settings = {**env, "VALORA_ENV": "test", "POSTGRES_DB": database, "POSTGRES_USER": owner,
                    "POSTGRES_PASSWORD": passwords[owner], "VALORA_RT_B2_LANE": lane, "VALORA_RT_B2_BINDINGS": json.dumps(bindings),
                    **{f"VALORA_{role.upper()}_PASSWORD": password for role, password in passwords.items()}}
        settings.pop("VALORA_SEC001_DISPOSABLE_PG", None)
        settings.pop("VALORA_SEC001_MIGRATOR_PASSWORD", None)
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", B2_HEAD], cwd=BACKEND, env=settings, check=True)
        if lane == "candidate":
            with psycopg.connect(host="127.0.0.1", port=55432, dbname=database, user=owner, password=passwords[owner]) as db:
                assert db.execute("SELECT version_num FROM public.alembic_version").fetchone() == (B2_HEAD,)
                with db.cursor() as cursor:
                    grant_lane(cursor, "b1252c0f0001", roles=B2_ROLES)
                    grant_b2_candidate(cursor)
            with b2_ci_opponent(settings, passwords[owner], expected) as opponent:
                cases["opponent"] = run_tests("B2-opponent", [*files, "-k", B2_OPPONENT_NODE],
                    {**settings, "VALORA_RT_B2_OPPONENT_PASSWORD": opponent})
            cases[lane] = run_tests("B2-candidate", [*files, "-k", f"not {B2_OPPONENT_NODE}"], settings)
        else:
            cases[lane] = run_tests("B2-migration", files, settings)
    return cases


def archived_test_nodes(env, revision, phase, tests=()):
    destination = Path(env["RUNNER_TEMP"]) / phase
    destination.mkdir()
    archive = subprocess.Popen(["git", "archive", revision], cwd=BACKEND.parent, stdout=subprocess.PIPE)
    with archive.stdout, tarfile.open(fileobj=archive.stdout, mode="r|") as archived:
        archived.extractall(destination, filter="data")
    if archive.wait() != 0:
        raise RuntimeError(f"Failed to read the exact tree for {phase}")
    backend = destination / "backend"
    return set(run_tests(phase, ["--collect-only", *tests], {**env, "PYTHONPATH": str(backend)},
                         collect=True, backend=backend))


def certified_baseline_nodes(env):
    nodes = archived_test_nodes(env, B2_CERTIFIED_BASELINE, "b2-certified-baseline")
    if len(nodes) != 2870:
        raise RuntimeError("The certified baseline does not contain exactly 2870 test nodes")
    return nodes


def security_environment():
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
    return env


def security_setup():
    env = security_environment()
    migrator = {**env, "POSTGRES_USER": "sec001_migrator",
                "POSTGRES_PASSWORD": env["VALORA_SEC001_MIGRATOR_PASSWORD"]}
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "a3252c0f0001"],
                   cwd=BACKEND, env=migrator, check=True)
    with psycopg.connect(host="127.0.0.1", port=55432, dbname="valora_sec001_stage1",
                         user="sec001_migrator", password=migrator["POSTGRES_PASSWORD"]) as db:
        db.execute("ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE INSERT, UPDATE, DELETE ON TABLES FROM sec001_app")
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=BACKEND, env=migrator, check=True)
    with psycopg.connect(host="127.0.0.1", port=55432, dbname="valora_sec001_stage1",
                         user="sec001_migrator", password=migrator["POSTGRES_PASSWORD"]) as db:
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
    return env, destination, expected, t2, t3

def security_remaining(env, *, shard=None):
    b1 = run_b1_lanes(env, shard=shard)
    b2 = run_b2_lanes(env)
    complete = run_tests("full-collection", ["--collect-only"], env, collect=True)
    baseline = certified_baseline_nodes(env)
    first_b2 = archived_test_nodes(env, B2_FIRST_CANDIDATE, "b2-first-candidate", [
        "tests/test_rt_b2_nccq.py", *(file for _, files in B2_LANES.values() for file in files),
    ])
    if len(first_b2) != 43 or first_b2 & baseline:
        raise RuntimeError("Expected 43 distinct first-candidate B2 nodes in the frozen correction checkpoint")
    return b1, b2, complete, baseline, first_b2

def v1_summary(destination, general, expected, t2, t3, b1, b2, complete, baseline, first_b2):
    union = general + expected + [node for phases in (b1, b2) for nodes in phases.values() for node in nodes]
    if len(set(union)) != len(union) or set(union) != set(complete) or not (baseline | first_b2) <= set(union):
        raise RuntimeError("Full backend collection differs from executed phase union")
    summary = {
        "backend_unique_PASS": len(complete), "FAIL": 0, "SKIP": 0,
        "T2_PASS": len(t2), "T3_PASS": len(t3), "tenant_route_nodes": 34,
        "PostgreSQL": 16, "app_role": "sec001_app", "migrator_role": "sec001_migrator",
        "B1_lanes": {name: len(nodes) for name, nodes in b1.items()},
        "B2_lanes": {name: len(nodes) for name, nodes in b2.items()},
        "B2_certified_baseline_nodes_preserved": len(baseline),
        "B2_first_candidate_nodes_preserved": len(first_b2),
    }
    (destination / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary), flush=True)


def security():
    env, destination, expected, t2, t3 = security_setup()
    regression_result = json.loads((destination / "regression.json").read_text(encoding="utf-8"))
    general = regression_result["collected"]
    b1, b2, complete, baseline, first_b2 = security_remaining(env)
    v1_summary(destination, general, expected, t2, t3, b1, b2, complete, baseline, first_b2)

def security_lane():
    env, _, _, _, _ = security_setup()
    security_remaining(env)


if __name__ == "__main__":
    os.chdir(BACKEND)
    if sys.argv[1] == "_pytest":
        raise SystemExit(pytest_child(sys.argv[2], sys.argv[3:]))
    if sys.argv[1] == "regression":
        regression()
    elif sys.argv[1] in ("regression-a", "regression-b"):
        regression(sys.argv[1][-1])
    elif sys.argv[1] == "security":
        security()
    elif sys.argv[1] == "security-lane":
        security_lane()
    elif sys.argv[1] == "security-a":
        run_b1_lanes(security_environment(), shard="a")
    elif sys.argv[1] == "security-b":
        env, _, _, _, _ = security_setup()
        security_remaining(env, shard="b")
    else:
        raise SystemExit("Expected regression[-a|-b] or security[-lane|-a|-b]")
