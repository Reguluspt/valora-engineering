"""Read GitHub's CI evidence and publish the protected App's PR check."""

import hashlib
import io
import json
import os
import subprocess
import zipfile
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from scope import Repository, classification, require

REPO = "Reguluspt/valora-engineering"
REPO_ID = 1297094320
WORKFLOW = ".github/workflows/ci.yml"
WORKFLOW_ID = 311085012
APP_ID = 6294289
MAX_ARCHIVE = 2 * 1024 * 1024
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


def archive_member(artifacts, run, name, member):
    matches = [a for a in artifacts if a["name"] == name and not a["expired"]]
    require(len(matches) == 1, f"Missing or ambiguous artifact {name}")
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
        found = [entry for entry in archive.infolist() if entry.filename == member]
        require(
            len(found) == 1 and found[0].file_size <= MAX_ARCHIVE,
            f"Missing or invalid evidence member {member}",
        )
        return json.loads(archive.read(found[0]))


def validate_jobs(jobs, run, route):
    required = FULL if route == "FULL" else LIGHT
    names = [job["name"] for job in jobs]
    expected = set(FULL)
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
                job["conclusion"] == "skipped", f"{name} is inconsistent with LIGHT"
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
        return
    # A reviewed CI change needs an exact base, head and blob approval from
    # repository settings. It still runs the entire FULL evidence gate.
    require(
        approval == f"{base}:{head}:{head_blob}",
        "CI workflow revision lacks an exact protected approval",
    )


def validate_run(run, subject, repo, allow_light):
    head, base = subject["head"]["sha"], subject["base"]["sha"]
    require(
        run["status"] == "completed" and run["conclusion"] == "success",
        "CI has not completed successfully",
    )
    repo.commit(head)
    repo.commit(base)
    require_trusted_workflow(repo, base, head, os.environ.get("APPROVED_FULL_WORKFLOW"))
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
    route = validate_selection(receipt, classification(repo, base, head), allow_light)
    validate_jobs(jobs["jobs"], run, route)
    if route == "FULL":
        summary = archive_member(
            artifacts["artifacts"], run, f"backend-node-evidence-{head}", "summary.json"
        )
        require(
            summary["backend_unique_PASS"] >= 2923
            and summary["FAIL"] == summary["SKIP"] == 0,
            "Mandatory backend evidence is incomplete",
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
