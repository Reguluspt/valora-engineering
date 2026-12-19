import copy
import unittest

from publish import (
    FULL,
    LIGHT,
    archive_member,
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


if __name__ == "__main__":
    unittest.main()
