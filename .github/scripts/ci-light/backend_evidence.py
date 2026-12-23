"""Validate compact evidence for isolated backend lanes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from scope import HEX_SHA, require


SCHEMA = 2
REPO_ID = 1297094320
WORKFLOW_ID = 311085012
PHASES = ("setup", "call", "teardown")
REGRESSION = ("regression",)
SEC = ("T2", "T3")
B1 = ("B1-a2", "B1-a3", "B1-opponent", "B1-candidate", "B1-migration")
B2 = ("B2-opponent", "B2-candidate", "B2-migration")
COLLECTIONS = ("SEC-collection", "full-collection", "b2-certified-baseline", "b2-first-candidate")
EXECUTION = {"regression": REGRESSION, "security": SEC + B1 + B2}
SHARD_EXECUTION = {
    "regression-a": REGRESSION,
    "regression-b": REGRESSION,
    "security-a": ("B1-candidate",),
    "security-b": EXECUTION["security"],
}
LANE_EXECUTION = EXECUTION | SHARD_EXECUTION
COLLECTION_LANES = {"security", "security-b"}
T1_FILES = {
    "tests/test_document_engine_api.py",
    "tests/test_document_engine_persistence.py",
    "tests/test_s5_acceptance.py",
}
# Hashes of sorted node IDs from the verified, digest-bound #778 artifact.
FROZEN_COLLECTIONS = {
    "b2-certified-baseline": (2870, "330ede351ec105ae1b31e1a0e5f7b29cb118ca14522d426d9d4adc1230b90f3f"),
    "b2-first-candidate": (43, "e49536b2d79451f296fdb6131568ade358ef8db1f3faf5d35a1418bfbb42154b"),
}
TENANT_NODES = {
    f"tests/test_document_engine_tenant_postgresql.py::test_tenant_route[r{n:02d}-{owner}]"
    for n in range(1, 18)
    for owner in ("own", "foreign")
}
# Keep this policy in the trusted publisher checkout. The lane payload supplies
# the independent collection, never its expected phase labels.
SEC_TENANT_FILE = "tests/test_document_engine_tenant_postgresql.py"
SEC_MIGRATION_FILE = "tests/test_document_engine_migration_postgresql.py"
T2_TERMS = ("tenant_route", "secondary_reference", "inconsistent_lineage", "legacy_references")
B1_OPPONENT_TERMS = ("supplier_handler", "group_grant_insertion")
B2_OPPONENT_TERMS = ("test_project_lock_serializes_nccq_opponent",)
B1_CANDIDATE_FILES = (
    "tests/test_rt_a_policy_foundation_postgresql.py",
    "tests/test_rt_a3_owner_recovery_postgresql.py",
    "tests/test_rt_a3_price_work_postgresql.py",
    "tests/test_rt_b1_group_trio_postgresql.py",
    "tests/test_rt_b1_v1_isolation.py",
)
B2_CANDIDATE_FILES = (
    "tests/test_rt_b2_history_postgresql.py",
    "tests/test_rt_b2_nccq_postgresql.py",
    "tests/test_rt_b2_nccq_transport.py",
)
FIXED_PHASE_FILES = {
    "B1-a2": ("tests/test_rt_a2_cutover_postgresql.py", "tests/test_rt_a2_owner_compatibility_postgresql.py"),
    "B1-a3": ("tests/test_rt_a3_migration_postgresql.py",),
    "B1-migration": ("tests/test_rt_b1_migration_postgresql.py",),
    "B2-migration": ("tests/test_rt_b2_migration_postgresql.py",),
}
# These exclusions mirror the candidate/opponent pytest -k split. Terms are
# matched case-insensitively on stable node IDs. If the collection and pytest
# selection ever disagree (for example because of marker keywords), stop.
SPLIT_PHASES = (
    ((SEC_TENANT_FILE,), T2_TERMS, "T2", "T3"),
    (B1_CANDIDATE_FILES, B1_OPPONENT_TERMS, "B1-opponent", "B1-candidate"),
    (B2_CANDIDATE_FILES, B2_OPPONENT_TERMS, "B2-opponent", "B2-candidate"),
)
FILE_PHASES = {path: phase for phase, paths in FIXED_PHASE_FILES.items() for path in paths}
FILE_PHASES[SEC_MIGRATION_FILE] = "T3"
FILE_SPLITS = {path: (terms, matched, remainder)
               for paths, terms, matched, remainder in SPLIT_PHASES for path in paths}
PLAN = hashlib.sha256(json.dumps(
    {"execution": EXECUTION, "files": FILE_PHASES, "splits": FILE_SPLITS},
    sort_keys=True, separators=(",", ":"),
).encode()).hexdigest()
MAX_JSON = 2 * 1024 * 1024


def decode_json(raw):
    def mapping(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "Duplicate evidence JSON field")
            result[key] = value
        return result

    def reject_constant(value):
        raise ValueError("Non-finite evidence JSON value")

    return json.loads(raw, object_pairs_hook=mapping, parse_constant=reject_constant)


def read_json(path, limit=MAX_JSON):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    require(len(raw) <= limit, "Evidence JSON exceeds size limit")
    return decode_json(raw)


SHARD_FILES = read_json(Path(__file__).with_name("backend_shard_plan.json"))
SHARD_PLAN = hashlib.sha256(json.dumps(
    {"base_plan": PLAN, "execution": SHARD_EXECUTION, "files": SHARD_FILES},
    sort_keys=True, separators=(",", ":"),
).encode()).hexdigest()


def node_set(nodes):
    require(isinstance(nodes, list) and nodes, "Missing node collection")
    require(all(isinstance(node, str) and node and "\n" not in node and "\r" not in node
                and "\0" not in node for node in nodes), "Malformed node ID")
    result = set(nodes)
    require(len(result) == len(nodes), "Duplicate collected node")
    return result


def node_hash(nodes):
    return hashlib.sha256(("\n".join(sorted(nodes)) + "\n").encode()).hexdigest()


def artifact_name(run_id, attempt, lane):
    return f"valora-backend-{run_id}-{attempt}-{lane}"


def expected_identity(run, base, head, tree, pr, workflow_blob):
    return {
        "repository_id": REPO_ID, "workflow_id": WORKFLOW_ID,
        "event": run["event"], "pr": pr, "base": base, "source_head": head,
        "source_tree": tree, "run_head": run["head_sha"], "run_id": run["id"],
        "attempt": run["run_attempt"], "workflow_blob": workflow_blob,
    }


def validate_identity(identity):
    for name in ("base", "source_head", "source_tree", "run_head", "workflow_blob"):
        require(isinstance(identity[name], str) and HEX_SHA.fullmatch(identity[name]),
                "Malformed pipeline identity")
    require(identity["source_head"] == identity["run_head"], "Source and run head differ")
    for name in ("run_id", "attempt"):
        require(type(identity[name]) is int and identity[name] > 0, "Invalid run identity")
    require(type(identity["repository_id"]) is int and identity["repository_id"] == REPO_ID
            and type(identity["workflow_id"]) is int and identity["workflow_id"] == WORKFLOW_ID,
            "Unexpected evidence repository or workflow")
    require((identity["event"] == "pull_request" and type(identity["pr"]) is int and identity["pr"] > 0)
            or (identity["event"] == "push" and identity["pr"] is None), "Invalid PR identity")


def checkpoint_identity():
    event = read_json(Path(os.environ["GITHUB_EVENT_PATH"]))
    event_name = os.environ["GITHUB_EVENT_NAME"]
    source = os.environ["VALORA_EXPECTED_SOURCE_SHA"]
    if event_name == "pull_request":
        pr = event["pull_request"]
        require(pr["head"]["sha"] == source, "PR event source mismatch")
        base, number = pr["base"]["sha"], pr["number"]
    else:
        require(event_name == "push" and event["after"] == source, "Unrecognized source event")
        base, number = event["before"], None

    def git(ref):
        return subprocess.check_output(["git", "rev-parse", ref], text=True).strip()

    require(git("HEAD") == source, "Backend source checkout mismatch")
    identity = expected_identity(
        {"event": event_name, "head_sha": source, "id": int(os.environ["GITHUB_RUN_ID"]),
         "run_attempt": int(os.environ["GITHUB_RUN_ATTEMPT"])},
        base, source, git("HEAD^{tree}"), number, git("HEAD:.github/workflows/ci.yml"),
    )
    require(int(os.environ["GITHUB_REPOSITORY_ID"]) == REPO_ID, "Backend repository mismatch")
    validate_identity(identity)
    return identity


def pack_lane(lane, read_report, identity, workflow_event_sha):
    """Compress repeated report rows by indexing the original collected node list."""
    validate_identity(identity)
    executions, collections = {}, {}
    for name in LANE_EXECUTION[lane]:
        report = read_report(name)
        require(type(report["exit_code"]) is int and report["exit_code"] == 0, "Test phase failed")
        nodes = report["collected"]
        node_set(nodes)
        index = {node: n for n, node in enumerate(nodes)}
        rows = [
            [index[row["nodeid"]], row["when"], row["outcome"], row["xfail"]]
            for row in report["reports"]
        ]
        executions[name] = {"collected": nodes, "reports": rows}
    if lane in COLLECTION_LANES:
        for name in COLLECTIONS:
            report = read_report(name)
            require(type(report["exit_code"]) is int and report["exit_code"] == 0
                    and report["reports"] == [], "Invalid independent collection")
            collections[name] = report["collected"]
    result = {
        "schema": SCHEMA, "plan": SHARD_PLAN if lane in SHARD_EXECUTION else PLAN,
        "lane": lane, "identity": identity,
        # On PR events this can be GitHub's temporary merge ref and is not source authorization.
        "workflow_event_sha": workflow_event_sha,
        "environment": {"os": platform.system(), "python": f"{sys.version_info.major}.{sys.version_info.minor}"},
        "executions": executions, "collections": collections,
    }
    validate_lane(result, lane, identity)
    return result


def validate_phase(report):
    require(isinstance(report, dict) and set(report) == {"collected", "reports"}, "Invalid execution report")
    nodes = node_set(report["collected"])
    rows = report["reports"]
    require(isinstance(rows, list) and len(rows) == len(nodes) * len(PHASES), "Missing execution phase")
    seen = set()
    for row in rows:
        require(isinstance(row, list) and len(row) == 4, "Malformed test outcome")
        index, when, outcome, xfail = row
        require(type(index) is int and 0 <= index < len(nodes) and when in PHASES
                and outcome == "passed" and xfail is False, "Non-passing test outcome")
        key = (index, when)
        require(key not in seen, "Duplicate test execution phase")
        seen.add(key)
    return nodes


def validate_lane(data, lane, expected):
    require(isinstance(data, dict) and set(data) == {
        "schema", "plan", "lane", "identity", "workflow_event_sha", "environment", "executions", "collections",
    }, "Invalid lane evidence schema")
    plan = SHARD_PLAN if lane in SHARD_EXECUTION else PLAN
    require(type(data["schema"]) is int and data["schema"] == SCHEMA and data["plan"] == plan
            and data["lane"] == lane, "Lane protocol or plan mismatch")
    require(isinstance(data["identity"], dict), "Invalid lane identity")
    validate_identity(data["identity"])
    require(data["identity"] == expected, "Lane differs from trusted pipeline identity")
    require(isinstance(data["workflow_event_sha"], str) and HEX_SHA.fullmatch(data["workflow_event_sha"]),
            "Invalid workflow event SHA")
    require(expected["event"] != "push" or data["workflow_event_sha"] == expected["source_head"],
            "Push event SHA differs from source")
    env = data["environment"]
    require(isinstance(env, dict) and set(env) == {"os", "python"}
            and env["os"] in ("Linux", "Windows") and env["python"] == "3.12", "Unrecognized lane runtime")
    executions, collections = data["executions"], data["collections"]
    require(isinstance(executions, dict) and set(executions) == set(LANE_EXECUTION[lane]),
            "Missing or unexpected execution phase")
    require(isinstance(collections, dict) and set(collections) == (
        set(COLLECTIONS) if lane in COLLECTION_LANES else set()), "Missing or unexpected collection")
    return ({phase: validate_phase(report) for phase, report in executions.items()},
            {name: node_set(nodes) for name, nodes in collections.items()})


def assigned_phases(collection):
    """Compute the one expected phase per node without using execution labels."""
    assignment = {phase: set() for phases in EXECUTION.values() for phase in phases}
    for node in collection:
        path, separator, _ = node.partition("::")
        require(bool(separator) and path.endswith(".py"), "Collection contains an invalid pytest node ID")
        if path in FILE_SPLITS:
            terms, matched, remainder = FILE_SPLITS[path]
            phase = matched if any(term in node.casefold() for term in terms) else remainder
        else:
            phase = FILE_PHASES.get(path, "regression")
        assignment[phase].add(node)
    return assignment


def summarize(regression, security, identity):
    reg, _ = validate_lane(regression, "regression", identity)
    sec, collection = validate_lane(security, "security", identity)
    require(regression["workflow_event_sha"] == security["workflow_event_sha"]
            and regression["environment"] == security["environment"], "Lanes used different event or runtime")
    return summarize_execution((reg, sec), collection)


def summarize_shards(shards, identity):
    require(set(shards) == set(SHARD_EXECUTION), "Missing or unexpected backend shard")
    validated = {lane: validate_lane(data, lane, identity) for lane, data in shards.items()}
    security = shards["security-b"]
    require(all(data["workflow_event_sha"] == security["workflow_event_sha"]
                and data["environment"] == security["environment"] for data in shards.values()),
            "Shards used different event or runtime")
    executions = {lane: execution for lane, (execution, _) in validated.items()}

    for phase, family, filenames in (
        ("regression", "regression", SHARD_FILES["regression_a"]),
        ("B1-candidate", "security", SHARD_FILES["b1_candidate_a"]),
    ):
        first = set(filenames)
        for shard in ("a", "b"):
            require(all((node.partition("::")[0] in first) == (shard == "a")
                        for node in executions[f"{family}-{shard}"][phase]),
                    f"Execution differs from assigned shard: {family}-{shard}")

    regression = executions["regression-a"]["regression"] | executions["regression-b"]["regression"]
    require(any(node.partition("::")[0] in T1_FILES for node in regression),
            "Missing Document Engine compatibility tests")
    return summarize_execution(executions.values(), validated["security-b"][1])


def summarize_execution(executions, collection):
    by_phase = {}
    node_count = 0
    for execution in executions:
        for phase, nodes in execution.items():
            by_phase.setdefault(phase, set()).update(nodes)
            node_count += len(nodes)
    observed = set().union(*by_phase.values())
    expected = collection["full-collection"]
    require(node_count == len(observed), "Node duplicated between phases or lanes")
    require(observed == expected, "Executed nodes differ from independent full collection")
    t2, t3 = by_phase["T2"], by_phase["T3"]
    require(t2 | t3 == collection["SEC-collection"] and TENANT_NODES <= t2, "SEC/T2/T3 coverage differs")
    assigned = assigned_phases(expected)
    for phase, actual in by_phase.items():
        require(actual == assigned[phase], f"Execution differs from its assigned phase: {phase}")
    for name, (count, digest) in FROZEN_COLLECTIONS.items():
        nodes = collection[name]
        require(len(nodes) == count and node_hash(nodes) == digest and nodes <= observed,
                "Certified node inventory was not preserved")
    return {
        "backend_unique_PASS": len(expected), "FAIL": 0, "SKIP": 0,
        "T2_PASS": len(t2), "T3_PASS": len(t3), "tenant_route_nodes": len(TENANT_NODES),
        "PostgreSQL": 16, "app_role": "sec001_app", "migrator_role": "sec001_migrator",
        "B1_lanes": {name[3:]: len(by_phase[name]) for name in B1},
        "B2_lanes": {name[3:]: len(by_phase[name]) for name in B2},
        "B2_certified_baseline_nodes_preserved": len(collection["b2-certified-baseline"]),
        "B2_first_candidate_nodes_preserved": len(collection["b2-first-candidate"]),
    }


def write_json(path, value):
    raw = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()
    require(len(raw) <= MAX_JSON, "Packed evidence exceeds size limit")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as stream:
        stream.write(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    pack = commands.add_parser("pack")
    pack.add_argument("lane", choices=tuple(LANE_EXECUTION))
    pack.add_argument("results", type=Path)
    pack.add_argument("output", type=Path)
    join = commands.add_parser("join")
    join.add_argument("regression", type=Path)
    join.add_argument("security", type=Path)
    join.add_argument("output", type=Path)
    join_shards = commands.add_parser("join-shards")
    join_shards.add_argument("artifacts", type=Path)
    join_shards.add_argument("output", type=Path)
    options = parser.parse_args()
    identity = checkpoint_identity()
    if options.action == "pack":
        evidence = pack_lane(options.lane, lambda name: read_json(options.results / f"{name}.json", 8 * MAX_JSON),
                             identity, os.environ["GITHUB_SHA"])
    elif options.action == "join":
        evidence = summarize(read_json(options.regression), read_json(options.security), identity)
    else:
        artifact_dirs = {lane: artifact_name(identity["run_id"], identity["attempt"], lane)
                         for lane in SHARD_EXECUTION}
        require({path.name for path in options.artifacts.iterdir()} == set(artifact_dirs.values()),
                "Missing or unexpected backend shard artifact")
        evidence = summarize_shards({lane: read_json(options.artifacts / name / "lane.json")
                                     for lane, name in artifact_dirs.items()}, identity)
    write_json(options.output, evidence)


if __name__ == "__main__":
    main()
