import copy
import io
import json
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from publish import (
    APP_ID,
    FULL,
    LIGHT,
    REPO,
    WORKFLOW_ID,
    archive_member,
    publish,
    require_trusted_workflow,
    validate_jobs,
    validate_selection,
)

HEAD = "a" * 40
RUN = {"id": 42, "run_attempt": 2, "head_sha": HEAD}


def jobs_for(route):
    contract = FULL if route == "FULL" else LIGHT
    return [
        {
            "name": name,
            "run_id": RUN["id"],
            "run_attempt": RUN["run_attempt"],
            "head_sha": HEAD,
            "status": "completed",
            "conclusion": "success" if name in contract else "skipped",
            "steps": [
                {"name": step, "status": "completed", "conclusion": "success"}
                for step in sorted(contract.get(name, ()))
            ],
        }
        for name in FULL
    ]


class GateTests(unittest.TestCase):
    def setUp(self):
        self.actual = {
            "base": "b" * 40,
            "merge_base": "b" * 40,
            "head": HEAD,
            "tree": "c" * 40,
            "paths": [{"path": "docs/index.md", "status": "M"}],
            "route": "LIGHT",
        }
        self.receipt = copy.deepcopy(self.actual)
        self.receipt["static_checks"] = {"result": "PASS"}

    def test_positive_routes(self):
        self.assertEqual(validate_selection(self.receipt, self.actual, True), "LIGHT")
        validate_jobs(jobs_for("LIGHT"), RUN, "LIGHT")
        self.receipt["route"] = "FULL"
        self.assertEqual(validate_selection(self.receipt, self.actual, False), "FULL")
        validate_jobs(jobs_for("FULL"), RUN, "FULL")

    def test_light_cannot_be_selected_when_opted_out(self):
        with self.assertRaisesRegex(ValueError, "outside the approved scope"):
            validate_selection(self.receipt, self.actual, False)

    def test_light_cannot_be_selected_for_out_of_scope_diff(self):
        self.actual["route"] = "FULL"
        with self.assertRaisesRegex(ValueError, "outside the approved scope"):
            validate_selection(self.receipt, self.actual, True)

    def test_wrong_head_or_run_attempt(self):
        self.receipt["head"] = "d" * 40
        with self.assertRaisesRegex(ValueError, "trusted Git head"):
            validate_selection(self.receipt, self.actual, True)
        jobs = jobs_for("LIGHT")
        jobs[0]["run_attempt"] = 1
        with self.assertRaisesRegex(ValueError, "different run, attempt or SHA"):
            validate_jobs(jobs, RUN, "LIGHT")

    def test_missing_job_or_evidence_step(self):
        jobs = jobs_for("FULL")
        with self.assertRaisesRegex(ValueError, "jobs are missing"):
            validate_jobs(jobs[1:], RUN, "FULL")
        route = next(job for job in jobs if job["name"] == "route")
        route["steps"] = [s for s in route["steps"] if "Preserve" not in s["name"]]
        with self.assertRaisesRegex(
            ValueError, "Preserve exact-source routing evidence"
        ):
            validate_jobs(jobs, RUN, "FULL")

    def test_missing_routing_artifact(self):
        with self.assertRaisesRegex(ValueError, "Missing or ambiguous artifact"):
            archive_member([], RUN, "valora-ci-route-2", "valora-ci-route.json")

    def test_changed_workflow_requires_exact_protected_approval(self):
        base, head = self.actual["base"], self.actual["head"]
        blob = "d" * 40

        class ChangedWorkflow:
            def git(self, command, ref):
                return (blob if ref.startswith(head) else "e" * 40).encode()

        repo = ChangedWorkflow()
        with self.assertRaisesRegex(ValueError, "lacks an exact protected approval"):
            require_trusted_workflow(repo, base, head, f"{base}:{head}:{'f' * 40}")
        require_trusted_workflow(repo, base, head, f"{base}:{head}:{blob}")

    def test_skipped_required_job_or_audit(self):
        jobs = jobs_for("LIGHT")
        backend = next(job for job in jobs if job["name"] == "backend")
        backend["conclusion"] = "skipped"
        with self.assertRaisesRegex(ValueError, "Required job backend"):
            validate_jobs(jobs, RUN, "LIGHT")
        backend["conclusion"] = "success"
        audit = next(
            step for step in backend["steps"] if "vulnerability" in step["name"]
        )
        audit["conclusion"] = "skipped"
        with self.assertRaisesRegex(
            ValueError, "backend/Run Python dependency vulnerability scan"
        ):
            validate_jobs(jobs, RUN, "LIGHT")


class PublishTests(unittest.TestCase):
    def setUp(self):
        self.subject = {"number": 7, "head": {"sha": HEAD}, "base": {"sha": "b" * 40}}
        self.workflow_run = {**RUN, "head_branch": "docs"}
        self.check = None
        self.latest_run = self.workflow_run
        self.writes = []
        self.persist_update = True
        self.enterContext(
            patch.dict("os.environ", {"APP_TOKEN": "app", "READ_TOKEN": "read"})
        )
        self.enterContext(patch("publish.urlopen", side_effect=self.github))

    def github(self, request, *, timeout):
        path = urlsplit(request.full_url).path.removeprefix(f"/repos/{REPO}/")
        method = request.get_method()
        if method == "GET":
            self.assertEqual(request.get_header("Authorization"), "Bearer read")
            if path == "pulls/7":
                return self.response({"state": "open", **self.subject})
            if path == f"actions/workflows/{WORKFLOW_ID}/runs":
                return self.response({"workflow_runs": [self.latest_run]})
            if path == f"commits/{HEAD}/check-runs":
                checks = [] if self.check is None else [self.check]
                return self.response({"total_count": len(checks), "check_runs": checks})
            self.assertEqual(path, "check-runs/19")
            return self.response(self.check)

        self.assertEqual(request.get_header("Authorization"), "Bearer app")
        data = json.loads(request.data)
        self.writes.append((method, path, data))
        if method == "POST":
            self.assertEqual(path, "check-runs")
            self.assertIsNone(self.check)
            self.check = {**data, "id": 19, "app": {"id": APP_ID}}
        else:
            self.assertEqual((method, path), ("PATCH", "check-runs/19"))
            self.assertEqual(set(data), {"status", "conclusion", "output"})
            if self.persist_update:
                self.check.update(data)
        return self.response(self.check)

    @staticmethod
    def response(value):
        return io.BytesIO(json.dumps(value).encode())

    def test_superseded_run_cannot_write_a_check(self):
        self.latest_run = {**self.workflow_run, "run_attempt": 3}
        with self.assertRaisesRegex(ValueError, "superseded"):
            publish(self.subject, self.workflow_run, "success", "Stale evidence")
        self.assertEqual(self.writes, [])

    def test_updates_pass_to_fail_on_the_same_attempt(self):
        publish(self.subject, self.workflow_run, "success", "Evidence verified")
        publish(self.subject, self.workflow_run, "failure", "Evidence unavailable")

        self.assertEqual(
            [entry[:2] for entry in self.writes],
            [
                ("POST", "check-runs"),
                ("PATCH", "check-runs/19"),
            ],
        )
        self.assertEqual(self.check["conclusion"], "failure")
        self.assertEqual(self.check["head_sha"], HEAD)
        self.assertEqual(self.check["external_id"], "valora-ci:7:42:2")
        self.assertEqual(self.check["output"]["summary"], "Evidence unavailable")

        publish(
            self.subject, self.workflow_run, "failure", "Evidence still unavailable"
        )
        with self.assertRaisesRegex(ValueError, "readback differs"):
            publish(self.subject, self.workflow_run, "success", "Evidence restored")
        self.assertEqual(len(self.writes), 2)
        self.assertEqual(self.check["conclusion"], "failure")

    def test_rejects_an_existing_check_with_the_wrong_app_before_updating(self):
        publish(self.subject, self.workflow_run, "success", "Evidence verified")
        self.check["app"] = {"id": APP_ID + 1}

        with self.assertRaisesRegex(ValueError, "check identity differs"):
            publish(self.subject, self.workflow_run, "failure", "Evidence unavailable")
        self.assertEqual(len(self.writes), 1)

    def test_rejects_a_stale_readback_after_updating(self):
        publish(self.subject, self.workflow_run, "success", "Evidence verified")
        self.persist_update = False

        with self.assertRaisesRegex(ValueError, "readback differs"):
            publish(self.subject, self.workflow_run, "failure", "Evidence unavailable")
        self.assertEqual(self.writes[-1][:2], ("PATCH", "check-runs/19"))


if __name__ == "__main__":
    unittest.main()
