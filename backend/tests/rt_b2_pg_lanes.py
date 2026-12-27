"""Check the exact RT-B.2 PostgreSQL identity at every guarded connection."""

from contextlib import contextmanager
from functools import lru_cache
from hashlib import file_digest
import json
import os
from pathlib import Path
import re
import secrets
import subprocess

import psycopg
from psycopg import sql
from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool


SOURCE = Path(__file__).resolve().parents[2]
F_ROOT = Path(r"F:\Project Valora\Tasks\VALORA_252_RT_B2_NCCQ")
BRANCH = "feat/valora-252-rt-b2-nccq-preparation"
MARKER = "VALORA-252-RT-B.2-NCCQ-PREPARATION"
B2 = "b2252c0f0001"
SYSTEM_ID = "7718813426920397688"
CERTIFIED_BASELINE = "c732b50e991db9b373eb4c00b2582a47db72ec26"
LOCAL_PORT = 45430
CI_PORT = 55432
ROLES = ("rt_b2_migrator", "rt_b2_app", "rt_b2_admission", "rt_b2_observer")
PREDECESSOR_ROLES = ("rt_b1_migrator", "rt_b1_app", "rt_b1_admission", "rt_b1_observer")
LANES = {"candidate": ("valora_rt_b2_candidate", B2), "migration": ("valora_rt_b2_migration", B2)}
PREDECESSORS = {
    "candidate": "valora_rt_b2_b1_candidate", "migration": "valora_rt_b2_b1_migration",
    "a2": "valora_rt_b2_a2_roundtrip", "a3": "valora_rt_b2_a3_qualification",
}
LOCAL_DATABASES = frozenset((*PREDECESSORS.values(), "valora_rt_b2_regression", *(name for name, _ in LANES.values())))


def _git(*args):
    return subprocess.check_output(["git", *args], cwd=SOURCE, text=True, timeout=10).strip()


def _powershell(code, *args):
    # Input is a fixed script. Its arguments and stdout stay in this process, never in pytest output.
    prefix = ["pwsh", "-NoProfile", "-NonInteractive", "-CommandWithArgs"]
    completed = subprocess.run([*prefix, code, *map(str, args)], capture_output=True, timeout=15, check=False)
    if completed.returncode:
        raise AssertionError("RT-B.2 Windows resource verification failed")
    return completed.stdout.decode("utf-8-sig").strip()


def _required_sha():
    sha = os.environ["VALORA_EXPECTED_SOURCE_SHA"]
    assert re.fullmatch(r"[0-9a-f]{40}", sha) and _git("rev-parse", "HEAD") == sha


def verify_b07_successor(scripts):
    """Verify the complete graph before selecting a historical migration step."""
    head = "b2252c0f0002"
    assert scripts.get_heads() == [head]
    assert scripts.get_revision(head).down_revision == B2
    assert len(list(scripts.walk_revisions())) == 68


@lru_cache(maxsize=1)
def verify_predecessor_prefix():
    entries = _git("ls-tree", "-r", CERTIFIED_BASELINE, "backend/alembic/versions").splitlines()
    assert len(entries) == 66
    expected_blobs = {}
    for entry in entries:
        description, relative = entry.split("\t", 1)
        mode, kind, expected = description.split()
        assert mode == "100644" and kind == "blob"
        expected_blobs[relative] = expected
    observed = subprocess.check_output(["git", "hash-object", "--stdin-paths"], cwd=SOURCE, text=True,
                                       input="\n".join(expected_blobs) + "\n").splitlines()
    assert observed == list(expected_blobs.values()), "Predecessor migration differs from the certified Git blob"
    return expected_blobs


def predecessor_migration_bytes(path):
    relative = path.relative_to(SOURCE).as_posix()
    expected = verify_predecessor_prefix()[relative]
    return subprocess.check_output(["git", "cat-file", "blob", expected], cwd=SOURCE)


def _local_source():
    assert os.name == "nt" and F_ROOT.is_dir() and SOURCE == F_ROOT / "worktree"
    assert Path(_git("rev-parse", "--path-format=absolute", "--git-common-dir")) == F_ROOT / "git-store"
    assert _git("branch", "--show-current") == BRANCH
    _required_sha()


def _local_listener(registry):
    data = F_ROOT / "pgdata"
    binaries = F_ROOT / "runtime" / "pgsql" / "bin"
    for directory in (F_ROOT, data, binaries, F_ROOT / "run", F_ROOT / "credentials"):
        assert directory.resolve(strict=True) == directory
    executable = binaries / "postgres.exe"
    expected = json.loads((F_ROOT / "evidence" / "edb-runtime-receipt.json").read_text(encoding="utf-8"))
    expected_digests = {record["exe"]: record["sha256"].lower() for record in expected["binaries"]}
    for binary in (executable, binaries / "pg_controldata.exe"):
        with binary.open("rb") as source:
            assert file_digest(source, "sha256").hexdigest() == expected_digests[binary.name]
    assert expected["postgres"] == "postgres (PostgreSQL) 16.16"
    pid, raw_data, started, port, *_ = (data / "postmaster.pid").read_text(encoding="utf-8").splitlines()
    assert pid.isdecimal() and started.isdecimal() and Path(raw_data) == data and int(port) == LOCAL_PORT
    assert registry["system_identifier"] == SYSTEM_ID and registry["server_port"] == LOCAL_PORT
    catalog = subprocess.check_output([str(binaries / "pg_controldata.exe"), str(data)], text=True, timeout=10)
    assert re.search(rf"^Database system identifier:\s+{SYSTEM_ID}\s*$", catalog, re.MULTILINE)
    windows = _powershell(
        '$ErrorActionPreference="Stop"; '
        '$listeners=@(Get-NetTCPConnection -State Listen -LocalPort 45430); '
        'if($listeners.Count -ne 1){throw "listener count"}; '
        '$row=$listeners[0]; $process=Get-CimInstance Win32_Process -Filter ("ProcessId=" + $row.OwningProcess); '
        '$owner=Invoke-CimMethod -InputObject $process -MethodName GetOwner; '
        '@{ pid=$row.OwningProcess; host=$row.LocalAddress; exe=$process.ExecutablePath; '
        'owner=($owner.Domain + "\\" + $owner.User) } | ConvertTo-Json -Compress'
    )
    found = json.loads(windows)
    assert found["pid"] == int(pid) and found["host"] == "127.0.0.1" and Path(found["exe"]) == executable
    assert found["owner"].casefold() == r"regulus\truon"


@lru_cache(maxsize=1)
def bindings():
    _required_sha()
    if os.environ.get("GITHUB_ACTIONS") == "true":
        assert os.environ.get("CI") == "true"
        registry = json.loads(os.environ["VALORA_RT_B2_BINDINGS"])
        assert registry["server_port"] in {5432, CI_PORT}
        assert re.fullmatch(r"[0-9]{16,22}", registry["system_identifier"])
        assert re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}", registry["server_address"])
        assert set(registry["databases"]) == {name for name, _ in LANES.values()}
        return registry, CI_PORT
    _local_source()
    registry = json.loads((F_ROOT / "run" / "pg-bindings.json").read_text(encoding="utf-8"))
    assert set(registry["databases"]) == LOCAL_DATABASES and registry["server_address"] == "127.0.0.1"
    _local_listener(registry)
    return registry, LOCAL_PORT


@lru_cache(maxsize=1)
def local_passwords():
    assert os.environ.get("GITHUB_ACTIONS") != "true"
    bindings()
    path = F_ROOT / "credentials" / "roles.dpapi.json"
    assert path.resolve(strict=True) == path
    found = _powershell(
        '$ErrorActionPreference="Stop"; '
        '$cipher=Get-Content -LiteralPath $args[0] -Raw | ConvertFrom-Json -AsHashtable; '
        '$clear=@{}; foreach($role in $cipher.Keys){ '
        '$value=ConvertTo-SecureString -String $cipher[$role]; '
        '$clear[$role]=[Net.NetworkCredential]::new("", $value).Password }; '
        '$clear | ConvertTo-Json -Compress', path
    )
    passwords = json.loads(found)
    assert set(passwords) == {*ROLES, *PREDECESSOR_ROLES, "rt_b2_regression_owner"}
    return passwords


def verify_connection(raw, registry, port, database, role, revision):
    _required_sha()
    record = registry["databases"][database]
    assert record["marker"] == f"{MARKER}/{database}/{registry['system_identifier']}"
    with raw.cursor() as cursor:
        cursor.execute("""SELECT current_database(), current_user, session_user, host(inet_server_addr()),
                        inet_server_port(), oid, shobj_description(oid, 'pg_database'), pg_postmaster_start_time()::text,
                        current_setting('server_version_num')::int FROM pg_database WHERE datname=current_database()""")
        facts = cursor.fetchone()
        expected = (database, role, role, registry["server_address"], registry["server_port"], record["oid"], record["marker"],
                    registry["postmaster_start"])
        assert facts[:8] == expected
        assert facts[8] == 160016 if port == LOCAL_PORT else 160000 <= facts[8] < 170000
        cursor.execute("""SELECT rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolreplication,
                       EXISTS (SELECT 1 FROM pg_auth_members WHERE member=oid)
                       FROM pg_roles WHERE rolname=current_user""")
        assert cursor.fetchone() == (False,) * 6
        if revision is not None and role not in ("rt_b2_observer", "rt_b1_observer"):
            cursor.execute("SELECT version_num FROM public.alembic_version")
            assert cursor.fetchall() == [(revision,)]
    raw.rollback()


def guarded_engine(wanted, *, role=ROLES[0], revision=None):
    assert wanted == os.environ["VALORA_RT_B2_LANE"] and role in ROLES
    database, expected = LANES[wanted]
    registry, port = bindings()
    password = (os.environ[f"VALORA_{role.upper()}_PASSWORD"] if os.environ.get("GITHUB_ACTIONS") == "true"
                else local_passwords()[role])
    url = URL.create("postgresql+psycopg", host="127.0.0.1", port=port, database=database, username=role, password=password)
    engine = create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": 5})

    @event.listens_for(engine, "checkout")
    def check(raw, _record, _proxy):
        verify_connection(raw, registry, port, database, role, revision or expected)

    return engine


def opponent_engine(password):
    assert os.environ["VALORA_RT_B2_LANE"] == "candidate"
    registry, port = bindings()
    database, _ = LANES["candidate"]
    role = "rt_b2_opponent"
    engine = create_engine(URL.create("postgresql+psycopg", host="127.0.0.1", port=port, database=database,
                                     username=role, password=password), poolclass=NullPool, connect_args={"connect_timeout": 5})

    @event.listens_for(engine, "checkout")
    def check(raw, _record, _proxy):
        verify_connection(raw, registry, port, database, role, None)

    return engine


@contextmanager
def provision_opponent():
    if os.environ.get("GITHUB_ACTIONS") == "true":
        yield os.environ["VALORA_RT_B2_OPPONENT_PASSWORD"]
        return
    registry, port = bindings()
    assert os.environ["VALORA_RT_B2_LANE"] == "candidate" and port == LOCAL_PORT
    database = LANES["candidate"][0]
    hba = F_ROOT / "pgdata" / "pg_hba.conf"
    assert hba.resolve(strict=True) == hba
    original = hba.read_bytes()
    role = "rt_b2_opponent"
    assert role.encode("ascii") not in original
    rule = f"host {database} {role} 127.0.0.1/32 scram-sha-256\nhost all {role} all reject\n".encode("ascii")
    bootstrap_path = F_ROOT / "credentials" / "bootstrap.dpapi"
    assert bootstrap_path.resolve(strict=True) == bootstrap_path
    bootstrap = _powershell(
        '$ErrorActionPreference="Stop"; '
        '$cipher=(Get-Content -LiteralPath $args[0] -Raw).Trim(); '
        '$value=ConvertTo-SecureString -String $cipher; '
        '[Net.NetworkCredential]::new("", $value).Password', bootstrap_path
    )
    assert len(bootstrap) == 64
    password = secrets.token_hex(24)
    owner = guarded_engine("candidate")
    try:
        with psycopg.connect(host="127.0.0.1", port=port, dbname="postgres", user="rt_b2_bootstrap", password=bootstrap,
                             autocommit=True, connect_timeout=5) as admin:
            assert admin.execute("SELECT system_identifier::text, pg_postmaster_start_time()::text FROM pg_control_system()").fetchone() == (
                registry["system_identifier"], registry["postmaster_start"])
            assert {name for name, in admin.execute("SELECT datname FROM pg_database WHERE NOT datistemplate AND datname <> 'postgres'")} == LOCAL_DATABASES
            admin.execute(sql.SQL("CREATE ROLE rt_b2_opponent LOGIN PASSWORD {} NOINHERIT NOSUPERUSER NOBYPASSRLS "
                                  "NOCREATEDB NOCREATEROLE NOREPLICATION").format(sql.Literal(password)))
            try:
                admin.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO rt_b2_opponent").format(sql.Identifier(database)))
                with owner.begin() as db:
                    db.exec_driver_sql("GRANT USAGE ON SCHEMA public TO rt_b2_opponent")
                    db.exec_driver_sql("GRANT SELECT (id,organization_id,row_version), UPDATE (row_version) ON public.projects TO rt_b2_opponent")
                hba.write_bytes(rule + original)
                assert admin.execute("SELECT pg_reload_conf()").fetchone() == (True,)
                for forbidden in sorted((LOCAL_DATABASES | {"postgres"}) - {database}):
                    try:
                        with psycopg.connect(host="127.0.0.1", port=port, dbname=forbidden, user=role, password=password,
                                             connect_timeout=5):
                            raise AssertionError("B2 opponent connected outside the candidate lane")
                    except psycopg.OperationalError as error:
                        assert "rejects connection" in str(error)
                yield password
            finally:
                try:
                    with owner.begin() as db:
                        db.exec_driver_sql("REVOKE SELECT (id,organization_id,row_version), UPDATE (row_version) "
                                           "ON public.projects FROM rt_b2_opponent")
                        db.exec_driver_sql("REVOKE USAGE ON SCHEMA public FROM rt_b2_opponent")
                    admin.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM rt_b2_opponent").format(sql.Identifier(database)))
                    admin.execute("DROP ROLE rt_b2_opponent")
                finally:
                    hba.write_bytes(original)
                    assert admin.execute("SELECT pg_reload_conf()").fetchone() == (True,)
                assert admin.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (role,)).fetchone() is None
                assert hba.read_bytes() == original
    finally:
        owner.dispose()
