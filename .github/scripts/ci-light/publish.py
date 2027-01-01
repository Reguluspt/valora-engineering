"""Read GitHub's CI evidence and publish the protected App's PR check."""

import hashlib
import io
import json
import os
import stat
import subprocess
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from backend_evidence import (
    SHARD_EXECUTION,
    artifact_name,
    decode_json,
    expected_identity,
    summarize,
    summarize_shards,
)
from scope import Repository, classification, require

REPO = "Reguluspt/valora-engineering"
REPO_ID = 1297094320
WORKFLOW = ".github/workflows/ci.yml"
WORKFLOW_ID = 311085012
APP_ID = 6294289
MAX_ARCHIVE = 2 * 1024 * 1024
V1_BLOB = "89a07abcd7e977eff69978333b37c4da0d92adda"
V2_BLOB = "8f9226e0f1cbcd0dd86da17fd6a1ce2b43084f03"
V3_BLOB = "d9b3ce901e48f0ea45f60567eaa7e59ea249aaf5"
WORKFLOW_VERSIONS = {V1_BLOB: 1, V2_BLOB: 2, V3_BLOB: 3}
SOURCE = {"Verify exact source commit", "Require a valid CI route"}
LIGHT = {
    "route": {"Classify the exact PR diff", "Preserve exact-source routing evidence"},
    "committed-whitespace": {
        "Verify exact source commit",
        "Verify committed whitespace hygiene",
    },
    "backend": SOURCE
    | {
        "Install backend dependencies",
        "Run Python dependency vulnerability scan",
        "Run security policy and secret scan",
    },
    "frontend": SOURCE
    | {"Install frontend dependencies", "Run Node dependency vulnerability scan"},
    "worker": SOURCE
    | {"Install worker dependencies", "Run Python dependency vulnerability scan"},
}
FULL = LIGHT | {
    "server-foundation": {
        "Verify exact source commit",
        "Validate SRV-0 release and private Compose shape",
        "Verify isolated HTTPS proxy trust and auth-header preservation",
    },
    "backend": LIGHT["backend"]
    | {
        "Run static checks and linting",
        "Run Alembic migration smoke tests",
        "Verify single migration head",
        "Verify SRV-0 required dependency readiness without AI/providers",
        "Preflight Chromium startup",
        "Run backend tests",
        "Build isolated NCCQ browser entry",
        "Run mandatory SEC-001 PostgreSQL16 tenant and migration tests",
        "Preserve exact-source backend test node evidence",
    },
    "frontend": LIGHT["frontend"]
    | {
        "Lint frontend",
        "Build frontend",
        "Verify NCCQ transport and feature entry stay outside the production bundle",
        "Run frontend unit tests",
    },
    "worker": LIGHT["worker"] | {"Run static checks and linting", "Run worker tests"},
}

LANE_STEPS = SOURCE | {
    "Preflight Chromium startup",
    "Install backend dependencies",
    "Pack exact-source backend lane evidence",
    "Upload exact-source backend lane evidence",
}
FULL_V2 = FULL | {
    "backend-regression": LANE_STEPS | {
        "Start RustFS (S3-compatible object storage)",
        "Bootstrap RustFS bucket for object-storage integration",
        "Run static checks and linting",
        "Run Alembic migration smoke tests",
        "Verify single migration head",
        "Verify SRV-0 required dependency readiness without AI/providers",
        "Run backend tests",
    },
    "backend-security": LANE_STEPS | {
        "Build isolated NCCQ browser entry",
        "Run mandatory SEC-001 PostgreSQL16 tenant and migration tests",
    },
    "backend": LIGHT["backend"] | {
        "Download exact-source regression evidence",
        "Download exact-source security evidence",
        "Verify complete two-lane backend evidence",
        "Preserve exact-source backend test node evidence",
    },
}
FULL_V3 = FULL | {
    "server-foundation": FULL["server-foundation"] | {"Validate local worker orchestration tooling"},
    "backend-regression (a)": FULL_V2["backend-regression"],
    "backend-regression (b)": FULL_V2["backend-regression"],
    "backend-security (a)": FULL_V2["backend-security"] - {
        "Preflight Chromium startup",
        "Build isolated NCCQ browser entry",
    },
    "backend-security (b)": FULL_V2["backend-security"],
    "backend": LIGHT["backend"] | {
        "Download exact-source backend shard evidence",
        "Verify complete four-lane backend evidence",
        "Preserve exact-source backend test node evidence",
    },
}
FULL_CONTRACTS = {1: FULL, 2: FULL_V2, 3: FULL_V3}

# GitHub leaves a single placeholder per matrix when the whole job is skipped.
LIGHT_V3_SKIPPED_JOBS = {
    "server-foundation",
    "backend-regression (${{ matrix.shard }})",
    "backend-security (${{ matrix.shard }})",
}


def request(path, token, *, method=None, json_body=None, limit=MAX_ARCHIVE):
    req = Request(
        f"https://api.github.com/repos/{REPO}/{path}",
        data=None if json_body is None else json.dumps(json_body).encode(),
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "valora-ci",
        },
    )
    # The authorization header must not follow the artifact redirect.
    req.add_unredirected_header("Authorization", f"Bearer {token}")
    with urlopen(req, timeout=30) as response:
        raw = response.read(limit + 1)
    require(len(raw) <= limit, "GitHub response exceeded the evidence size limit")
    return raw


def get(path):
    return json.loads(request(path, os.environ["READ_TOKEN"]))


def archive_member(artifacts, run, name, member, *, single=False):
    matches = [a for a in artifacts if a["name"] == name]
    require(len(matches) == 1 and not matches[0]["expired"], f"Missing or ambiguous artifact {name}")
    artifact = matches[0]
    bound = artifact["workflow_run"]
    require(
        (bound["id"], bound["repository_id"], bound["head_sha"])
        == (run["id"], REPO_ID, run["head_sha"])
        and artifact["created_at"] >= run["run_started_at"],
        "Artifact is not bound to the exact run attempt",
    )
    raw = request(
        f"actions/artifacts/{int(artifact['id'])}/zip", os.environ["READ_TOKEN"]
    )
    require(
        len(raw) == artifact["size_in_bytes"]
        and "sha256:" + hashlib.sha256(raw).hexdigest() == artifact["digest"],
        "Artifact digest mismatch",
    )
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        require(0 < len(entries) <= 64, "Unexpected number of archive members")
        seen = set()
        for entry in entries:
            path = PurePosixPath(entry.filename)
            file_type = stat.S_IFMT(entry.external_attr >> 16)
            require(
                not path.is_absolute()
                and len(path.parts) == 1
                and path.name == entry.filename == entry.orig_filename
                and path.suffix == ".json"
                and chr(92) not in entry.filename
                and path.name not in seen
                and file_type in (0, stat.S_IFREG)
                and not entry.flag_bits & 1,
                "Invalid or duplicate archive member",
            )
            seen.add(path.name)
        require(not single or seen == {member}, "Unexpected members in lane archive")
        require(member in seen, f"Missing evidence member {member}")
        entry = archive.getinfo(member)
        require(entry.file_size <= MAX_ARCHIVE, "Expanded evidence exceeds size limit")
        with archive.open(entry) as stream:
            content = stream.read(MAX_ARCHIVE + 1)
        require(len(content) <= MAX_ARCHIVE, "Expanded evidence exceeds size limit")
        return decode_json(content)


def validate_jobs(jobs, run, route, version=1):
    require(route in {"FULL", "LIGHT"} and version in FULL_CONTRACTS, "Unknown job contract")
    full = FULL_CONTRACTS[version]
    required = full if route == "FULL" else LIGHT
    names = [job["name"] for job in jobs]
    expected = set(full)
    if version == 3 and route == "LIGHT":
        expected = set(LIGHT) | LIGHT_V3_SKIPPED_JOBS
    require(
        set(names) == expected and len(names) == len(expected),
        "CI jobs are missing, duplicated or unexpected",
    )
    for job in jobs:
        name = job["name"]
        require(
            (job["run_id"], job["run_attempt"], job["head_sha"])
            == (run["id"], run["run_attempt"], run["head_sha"]),
            f"{name} is from a different run, attempt or SHA",
        )
        if name not in required:
            require(
                (job["status"], job["conclusion"]) == ("completed", "skipped"),
                f"{name} is inconsistent with LIGHT"
            )
            continue
        require(
            (job["status"], job["conclusion"]) == ("completed", "success"),
            f"Required job {name} did not execute successfully",
        )
        for step in required[name]:
            records = [s for s in job["steps"] if s["name"] == step]
            require(
                len(records) == 1
                and (records[0]["status"], records[0]["conclusion"])
                == ("completed", "success"),
                f"Required step {name}/{step} did not execute successfully",
            )


def validate_selection(receipt, actual, allow_light):
    for key in ("base", "merge_base", "head", "tree", "paths"):
        require(
            receipt[key] == actual[key],
            f"Routing evidence differs from trusted Git {key}",
        )
    route = receipt["route"]
    require(route in {"LIGHT", "FULL"}, "Invalid route")
    if route == "LIGHT":
        require(
            allow_light
            and actual["route"] == "LIGHT"
            and receipt["static_checks"]["result"] == "PASS",
            "LIGHT was selected outside the approved scope or static validation failed",
        )
    return route


def require_trusted_workflow(repo, base, head, approval):
    base_blob = repo.git("rev-parse", f"{base}:{WORKFLOW}").decode().strip()
    head_blob = repo.git("rev-parse", f"{head}:{WORKFLOW}").decode().strip()
    if base_blob == head_blob:
        return head_blob
    # A reviewed CI change needs an exact base, head and blob approval from
    # repository settings. It still runs the entire FULL evidence gate.
    require(
        approval == f"{base}:{head}:{head_blob}",
        "CI workflow revision lacks an exact protected approval",
    )
    return head_blob


def reconcile_backend(artifacts, run, identity, version):
    labels = tuple(SHARD_EXECUTION) if version == 3 else ("regression", "security")
    names = {lane: artifact_name(run["id"], run["run_attempt"], lane) for lane in labels}
    if version == 3:
        prefix = artifact_name(run["id"], run["run_attempt"], "")
        actual = [item["name"] for item in artifacts if item["name"].startswith(prefix)]
        require(sorted(actual) == sorted(names.values()), "Missing, duplicate or unexpected backend shard artifact")
    lanes = {lane: archive_member(artifacts, run, name, "lane.json", single=True)
             for lane, name in names.items()}
    if version == 3:
        expected = summarize_shards(lanes, identity)
    else:
        expected = summarize(lanes["regression"], lanes["security"], identity)
    require(all(data["environment"]["os"] == "Linux" for data in lanes.values()),
            "GitHub backend evidence must use the Ubuntu runner contract")
    return expected


def validate_run(run, subject, repo, allow_light):
    head, base = subject["head"]["sha"], subject["base"]["sha"]
    require(
        run["status"] == "completed" and run["conclusion"] == "success",
        "CI has not completed successfully",
    )
    repo.commit(head)
    repo.commit(base)
    blob = require_trusted_workflow(repo, base, head, os.environ.get("APPROVED_FULL_WORKFLOW"))
    version = WORKFLOW_VERSIONS.get(blob)
    require(version is not None, "No verifier for the exact CI workflow blob")
    path = f"actions/runs/{run['id']}"
    jobs = get(f"{path}/attempts/{run['run_attempt']}/jobs?per_page=100")
    artifacts = get(f"{path}/artifacts?per_page=100")
    require(
        jobs["total_count"] == len(jobs["jobs"])
        and artifacts["total_count"] == len(artifacts["artifacts"]),
        "GitHub CI evidence is incomplete",
    )
    receipt = archive_member(
        artifacts["artifacts"],
        run,
        f"valora-ci-route-{run['run_attempt']}",
        "valora-ci-route.json",
    )
    actual = classification(repo, base, head)
    route = validate_selection(receipt, actual, allow_light)
    validate_jobs(jobs["jobs"], run, route, version)
    if route == "FULL":
        summary = archive_member(
            artifacts["artifacts"], run, f"backend-node-evidence-{head}", "summary.json"
        )
        if version == 1:
            require(
                summary["backend_unique_PASS"] >= 2923
                and summary["FAIL"] == summary["SKIP"] == 0,
                "Mandatory backend evidence is incomplete",
            )
        else:
            identity = expected_identity(run, base, head, actual["tree"], subject["number"], blob)
            expected = reconcile_backend(artifacts["artifacts"], run, identity, version)
            require(
                json.dumps(summary, sort_keys=True) == json.dumps(expected, sort_keys=True),
                "Published backend summary differs from independent lane reconciliation",
            )
    return route


def check_identity(check):
    return (
        check["id"],
        check["app"]["id"],
        check["name"],
        check["head_sha"],
        check["external_id"],
    )


def publish(subject, run, conclusion, message):
    head = subject["head"]["sha"]
    current = get(f"pulls/{subject['number']}")
    require(
        (current["state"], current["base"]["sha"], current["head"]["sha"])
        == ("open", subject["base"]["sha"], head),
        "PR changed during verification",
    )
    query = urlencode(
        {
            "head_sha": head,
            "branch": run["head_branch"],
            "event": "pull_request",
            "per_page": 1,
        }
    )
    newest = get(f"actions/workflows/{WORKFLOW_ID}/runs?{query}")["workflow_runs"]
    require(
        newest
        and (newest[0]["id"], newest[0]["run_attempt"])
        == (run["id"], run["run_attempt"]),
        "CI run was superseded",
    )
    external_id = f"valora-ci:{subject['number']}:{run['id']}:{run['run_attempt']}"
    payload = {
        "name": "valora-ci",
        "head_sha": head,
        "external_id": external_id,
        "status": "completed",
        "conclusion": conclusion,
        "details_url": f"https://github.com/{REPO}/actions/runs/{run['id']}/attempts/{run['run_attempt']}",
        "output": {"title": f"Valora CI {conclusion}", "summary": message},
    }
    query = urlencode(
        {"check_name": "valora-ci", "app_id": APP_ID, "filter": "all", "per_page": 100}
    )
    checks = get(f"commits/{head}/check-runs?{query}")
    require(
        checks["total_count"] == len(checks["check_runs"]),
        "App status listing is incomplete",
    )
    existing = [
        item for item in checks["check_runs"] if item.get("external_id") == external_id
    ]
    require(len(existing) <= 1, "Duplicate App check identity")
    result = (
        existing[0]
        if existing
        else json.loads(
            request("check-runs", os.environ["APP_TOKEN"], json_body=payload)
        )
    )
    check_id = int(result["id"])
    path = f"check-runs/{check_id}"
    expected_identity = (check_id, APP_ID, "valora-ci", head, external_id)
    check = get(path)
    if (
        existing
        and conclusion == "failure"
        and (check["status"], check["conclusion"]) != ("completed", "failure")
    ):
        require(
            check_identity(check) == expected_identity,
            "Existing App check identity differs before update",
        )
        request(
            path,
            os.environ["APP_TOKEN"],
            method="PATCH",
            json_body={
                "status": "completed",
                "conclusion": "failure",
                "output": payload["output"],
            },
        )
        check = get(path)
    require(
        check_identity(check) == expected_identity
        and (check["status"], check["conclusion"]) == ("completed", conclusion),
        "App check readback differs from the verified result",
    )
    print(f"App check {check['id']} {conclusion} for PR #{subject['number']} at {head}")


def main():
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    trigger = event["workflow_run"]
    run = get(
        f"actions/runs/{int(trigger['id'])}/attempts/{int(trigger['run_attempt'])}"
    )
    require(
        (run["workflow_id"], run["path"], run["event"], run["repository"]["id"])
        == (WORKFLOW_ID, WORKFLOW, "pull_request", REPO_ID)
        and trigger["head_sha"] == run["head_sha"],
        "Unexpected CI workflow identity",
    )
    canary = os.environ.get("CANARY_REF")
    allowed_bases = {"main", canary} if canary else {"main"}
    links = run["pull_requests"] or get(f"commits/{run['head_sha']}/pulls?per_page=100")
    subjects = [
        p
        for p in links
        if p["base"]["ref"] in allowed_bases and p["head"]["sha"] == run["head_sha"]
    ]
    if not subjects:
        print("No matching current Valora PR")
        return
    require(len(subjects) == 1, "Ambiguous PR for CI workflow run")
    linked = subjects[0]
    pr = get(f"pulls/{int(linked['number'])}")
    if pr["state"] != "open" or pr["head"]["sha"] != run["head_sha"]:
        print("PR closed or superseded")
        return
    require(
        pr["base"]["repo"]["id"] == REPO_ID
        and pr["base"]["ref"] in allowed_bases
        and pr["head"]["repo"]["id"] == run["head_repository"]["id"],
        "PR is outside the approved repository context",
    )
    try:
        require(
            linked["base"]["sha"] == pr["base"]["sha"],
            "PR base has changed since CI ran",
        )
        repo = Repository(Path.cwd())
        for sha in (pr["head"]["sha"], pr["base"]["sha"]):
            require(
                len(sha) == 40 and all(c in "0123456789abcdef" for c in sha),
                "Invalid source SHA",
            )
            repo.git("fetch", "--no-tags", "--no-recurse-submodules", "origin", sha)
        allow_light = pr["head"]["repo"]["id"] == REPO_ID and (
            pr["base"]["ref"] == canary or os.environ.get("LIGHT_ENABLED") == "true"
        )
        result = validate_run(run, pr, repo, allow_light)
    except ValueError as error:
        publish(pr, run, "failure", str(error))
        return
    except (
        KeyError,
        TypeError,
        OSError,
        subprocess.CalledProcessError,
        zipfile.BadZipFile,
        RuntimeError,
    ):
        publish(
            pr,
            run,
            "failure",
            "Could not verify CI evidence for the exact PR snapshot.",
        )
        return
    publish(
        pr,
        run,
        "success",
        f"{result} evidence verified for the current PR base, head and tree.",
    )


if __name__ == "__main__":
    main()
