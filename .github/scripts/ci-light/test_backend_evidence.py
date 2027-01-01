import ast
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import unittest
import zipfile
from unittest.mock import patch

import backend_evidence as evidence
import publish
from test_publish import RUN, jobs_for

BASE, HEAD, TREE = "b" * 40, RUN["head_sha"], "c" * 40
SUBJECT = {"number": 288, "base": {"sha": BASE}, "head": {"sha": HEAD}}
COMPLETED = {**RUN, "event": "pull_request", "status": "completed", "conclusion": "success",
             "run_started_at": "2026-01-01T10:00:00Z"}
IDENTITY = evidence.expected_identity(COMPLETED, BASE, HEAD, TREE, 288, publish.V2_BLOB)
EVENT_SHA = "f" * 40


def phase(nodes, execute=True):
    return {"exit_code": 0, "collected": nodes,
            "reports": [{"nodeid": node, "when": when, "outcome": "passed", "xfail": False}
                        for node in nodes for when in evidence.PHASES] if execute else []}


class BackendGateTests(unittest.TestCase):
    def setUp(self):
        groups = {
            "regression": ["test.py::test_first", "test.py::test_second"],
            "T2": sorted(evidence.TENANT_NODES),
            "T3": ["tests/test_document_engine_migration_postgresql.py::test_upgrade"],
            "B1-a2": ["tests/test_rt_a2_cutover_postgresql.py::test_cutover"],
            "B1-a3": ["tests/test_rt_a3_migration_postgresql.py::test_upgrade"],
            "B1-opponent": ["tests/test_rt_b1_group_trio_postgresql.py::test_supplier_handler[new]"],
            "B1-candidate": ["tests/test_rt_b1_group_trio_postgresql.py::test_candidate"],
            "B1-migration": ["tests/test_rt_b1_migration_postgresql.py::test_upgrade"],
            "B2-opponent": ["tests/test_rt_b2_nccq_postgresql.py::test_project_lock_serializes_nccq_opponent"],
            "B2-candidate": ["tests/test_rt_b2_nccq_postgresql.py::test_candidate"],
            "B2-migration": ["tests/test_rt_b2_migration_postgresql.py::test_upgrade"],
        }
        full = sorted({node for nodes in groups.values() for node in nodes})
        refs = {"b2-certified-baseline": groups["regression"][:1],
                "b2-first-candidate": groups["B2-candidate"]}
        fake_hashes = {k: (len(v), evidence.node_hash(v)) for k, v in refs.items()}
        self.enterContext(patch.object(evidence, "FROZEN_COLLECTIONS", fake_hashes))
        self.reports = {name: phase(nodes) for name, nodes in groups.items()}
        self.reports.update({name: phase(nodes, False) for name, nodes in {
            **refs, "full-collection": full, "SEC-collection": groups["T2"] + groups["T3"]
        }.items()})
        with patch.object(evidence.platform, "system", return_value="Linux"):
            self.reg, self.sec = (evidence.pack_lane(lane, self.reports.__getitem__, IDENTITY, EVENT_SHA)
                                  for lane in ("regression", "security"))
        self.summary = evidence.summarize(self.reg, self.sec, IDENTITY)

    def test_exact_union_uses_independent_collection(self):
        self.assertEqual(self.summary["backend_unique_PASS"], len(self.reports["full-collection"]["collected"]))
        self.assertEqual(self.summary["tenant_route_nodes"], 34)

    def four_shards(self, identity=IDENTITY):
        reports = copy.deepcopy(self.reports)
        regression_a = "tests/test_s5_acceptance.py::test_compatibility"
        regression_b = "test.py::test_first"
        security_a = "tests/test_rt_b1_group_trio_postgresql.py::test_candidate"
        security_b = "tests/test_rt_a3_price_work_postgresql.py::test_confirmation"
        full = set(reports["full-collection"]["collected"])
        full.remove("test.py::test_second")
        full.update((regression_a, security_b))
        reports["full-collection"] = phase(sorted(full), False)
        shard_reports = {
            "regression-a": {"regression": phase([regression_a])},
            "regression-b": {"regression": phase([regression_b])},
            "security-a": {"B1-candidate": phase([security_a])},
            "security-b": reports | {"B1-candidate": phase([security_b])},
        }
        with patch.object(evidence.platform, "system", return_value="Linux"):
            return {lane: evidence.pack_lane(lane, values.__getitem__, identity, EVENT_SHA)
                    for lane, values in shard_reports.items()}

    def test_four_shards_preserve_full_summary(self):
        summary = evidence.summarize_shards(self.four_shards(), IDENTITY)
        self.assertEqual(summary, self.summary | {
            "backend_unique_PASS": self.summary["backend_unique_PASS"] + 1,
            "B1_lanes": self.summary["B1_lanes"] | {"candidate": 2},
        })

    def test_four_shards_reject_incomplete_or_misassigned_evidence(self):
        shards = self.four_shards()
        failed_teardown = copy.deepcopy(shards)
        report = failed_teardown["regression-a"]["executions"]["regression"]["reports"][2]
        report[2] = "skipped"
        with self.assertRaisesRegex(ValueError, "Non-passing test outcome"):
            evidence.summarize_shards(failed_teardown, IDENTITY)
        for label, update in (
            ("missing shard", lambda data: data.pop("security-a")),
            ("other attempt", lambda data: data["security-a"]["identity"].update(attempt=9)),
            ("other workflow event", lambda data: data["security-a"].update(workflow_event_sha=HEAD)),
        ):
            data = copy.deepcopy(shards)
            with self.subTest(label=label), self.assertRaises(ValueError):
                update(data)
                evidence.summarize_shards(data, IDENTITY)
        first = shards["regression-a"]["executions"]
        second = shards["regression-b"]["executions"]
        first["regression"], second["regression"] = second["regression"], first["regression"]
        with self.assertRaisesRegex(ValueError, "assigned shard"):
            evidence.summarize_shards(shards, IDENTITY)

    def test_missing_duplicate_replaced_node_and_collection_fail(self):
        for label, mutate in [
            ("missing", lambda reg, sec: reg["executions"]["regression"]["reports"].pop()),
            ("duplicate outcome", lambda reg, sec: reg["executions"]["regression"]["reports"].__setitem__(
                0, reg["executions"]["regression"]["reports"][1])),
            ("duplicate collected", lambda reg, sec: reg["executions"]["regression"]["collected"].__setitem__(
                0, reg["executions"]["regression"]["collected"][1])),
            ("duplicate across lanes", lambda reg, sec: reg["executions"]["regression"]["collected"].__setitem__(
                0, sec["executions"]["T2"]["collected"][0])),
            ("replace same size", lambda reg, sec: reg["executions"]["regression"]["collected"].__setitem__(
                0, "unknown.py::test_missing")),
            ("missing T2", lambda reg, sec: sec["executions"].pop("T2")),
            ("missing B2", lambda reg, sec: sec["executions"].pop("B2-opponent")),
            ("missing full collection", lambda reg, sec: sec["collections"].pop("full-collection")),
            ("changed frozen baseline", lambda reg, sec: sec["collections"]["b2-certified-baseline"].__setitem__(
                0, "test.py::test_second")),
        ]:
            with self.subTest(label=label):
                reg, sec = copy.deepcopy((self.reg, self.sec))
                mutate(reg, sec)
                with self.assertRaises(ValueError):
                    evidence.summarize(reg, sec, IDENTITY)

    def test_swap_one_tenant_between_t2_and_t3_is_rejected(self):
        sec = copy.deepcopy(self.sec)
        t2 = sec["executions"]["T2"]["collected"]
        t3 = sec["executions"]["T3"]["collected"]
        t2[0], t3[0] = t3[0], t2[0]
        with self.assertRaisesRegex(ValueError, "SEC/T2/T3"):
            evidence.summarize(self.reg, sec, IDENTITY)

    def test_rejects_misassigned_backend_phases(self):
        for left, right in (("B1-candidate", "B1-migration"), ("B1-candidate", "B2-candidate")):
            with self.subTest(left=left, right=right):
                sec = copy.deepcopy(self.sec)
                phases = sec["executions"]
                phases[left], phases[right] = phases[right], phases[left]
                with self.assertRaisesRegex(ValueError, "differs from its assigned phase"):
                    evidence.summarize(self.reg, sec, IDENTITY)

    def test_rejects_candidate_opponent_exchange_at_same_counts(self):
        sec = copy.deepcopy(self.sec)
        for family in ("B1", "B2"):
            with self.subTest(family=family):
                phases = sec["executions"]
                candidate, opponent = (f"{family}-{suffix}" for suffix in ("candidate", "opponent"))
                phases[candidate], phases[opponent] = phases[opponent], phases[candidate]
                with self.assertRaisesRegex(ValueError, "differs from its assigned phase"):
                    evidence.summarize(self.reg, sec, IDENTITY)
                phases[candidate], phases[opponent] = phases[opponent], phases[candidate]

    def test_assigns_future_nodes_by_path_and_selector(self):
        added = [
            "tests/test_rt_b1_group_trio_postgresql.py::test_new_candidate[0]",
            "tests/test_rt_b1_group_trio_postgresql.py::test_new_group_grant_insertion[1]",
            "tests/test_rt_b2_migration_postgresql.py::test_new_migration",
            "tests/test_document_engine_tenant_postgresql.py::test_secondary_reference[new]",
            "tests/test_new_module.py::test_first",
        ]
        expected = ("B1-candidate", "B1-opponent", "B2-migration", "T2", "regression")
        assignment = evidence.assigned_phases(added)
        self.assertEqual({phase: nodes for phase, nodes in assignment.items() if nodes},
                         {phase: {node} for node, phase in zip(added, expected)})

    def test_policy_matches_fixture_file_lists_and_selectors(self):
        fixture = Path(__file__).resolve().parents[1] / "sec001_pg_fixture.py"
        names = ("SEC_FILES", "SELECTOR", "B1_LANES", "B1_OPPONENT_NODES",
                 "B2_LANES", "B2_OPPONENT_NODE")
        declared = {
            target.id: ast.literal_eval(statement.value)
            for statement in ast.parse(fixture.read_bytes()).body
            if isinstance(statement, ast.Assign)
            for target in statement.targets
            if isinstance(target, ast.Name) and target.id in names
        }
        self.assertEqual(tuple(declared["SEC_FILES"]), (evidence.SEC_TENANT_FILE, evidence.SEC_MIGRATION_FILE))
        self.assertEqual(tuple(declared["SELECTOR"].split(" or ")), evidence.T2_TERMS)
        self.assertEqual(tuple(declared["B1_OPPONENT_NODES"].split(" or ")), evidence.B1_OPPONENT_TERMS)
        self.assertEqual((declared["B2_OPPONENT_NODE"],), evidence.B2_OPPONENT_TERMS)
        self.assertEqual(tuple(declared["B1_LANES"]["candidate"][-1]), evidence.B1_CANDIDATE_FILES)
        self.assertEqual(tuple(declared["B2_LANES"]["candidate"][-1]), evidence.B2_CANDIDATE_FILES)
        self.assertEqual(
            {f"{family}-{phase}": tuple(group[-1])
             for family in ("B1", "B2") for phase, group in declared[f"{family}_LANES"].items()
             if phase != "candidate"},
            evidence.FIXED_PHASE_FILES,
        )

    def test_skip_xfail_xpass_and_teardown_failure(self):
        for when, outcome, xfail in (("call", "skipped", False), ("call", "skipped", True),
                                     ("call", "passed", True), ("teardown", "failed", False)):
            reg = copy.deepcopy(self.reg)
            row = next(row for row in reg["executions"]["regression"]["reports"] if row[1] == when)
            row[2:] = [outcome, xfail]
            with self.subTest(when=when, outcome=outcome, xfail=xfail), self.assertRaises(ValueError):
                evidence.summarize(reg, self.sec, IDENTITY)

    def test_rejects_wrong_identity_schema_and_plan(self):
        for key, value in (("pr", 287), ("run_id", 99), ("attempt", 1), ("base", HEAD), ("source_tree", BASE),
                           ("source_head", BASE), ("run_head", BASE), ("repository_id", 9), ("workflow_id", 9),
                           ("event", "push"), ("workflow_blob", publish.V1_BLOB)):
            reg = copy.deepcopy(self.reg)
            reg["identity"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                evidence.summarize(reg, self.sec, IDENTITY)
        for key, value in (("schema", 1), ("plan", "different"), ("lane", "security"),
                           ("workflow_event_sha", BASE)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                evidence.summarize(self.reg | {key: value}, self.sec, IDENTITY)

    @staticmethod
    def v2_jobs(route):
        contract = publish.FULL_V2 if route == "FULL" else publish.LIGHT
        return [
            {"name": name, "run_id": RUN["id"], "run_attempt": RUN["run_attempt"], "head_sha": HEAD,
             "status": "completed", "conclusion": "success" if name in contract else "skipped",
             "steps": [{"name": step, "status": "completed", "conclusion": "success"}
                       for step in sorted(contract.get(name, ())) ]}
            for name in publish.FULL_V2
        ]

    def validate_run(self, version, route, *, blob=None, jobs=None, approval=None, summary=None):
        actual = {"base": BASE, "merge_base": BASE, "head": HEAD, "tree": TREE,
                  "paths": [{"path": "docs/index.md", "status": "M"}], "route": route}
        receipt = actual | {"static_checks": {"result": "PASS"}}
        blob = blob or (publish.V1_BLOB if version == 1 else publish.V2_BLOB)
        jobs = jobs if jobs is not None else (jobs_for(route) if version == 1 else self.v2_jobs(route))
        expected = {
            "valora-ci-route-2": receipt, f"backend-node-evidence-{HEAD}": summary or self.summary,
            "valora-backend-42-2-regression": self.reg, "valora-backend-42-2-security": self.sec,
        }

        class Repo:
            def commit(self, sha):
                return sha

            def git(self, _, ref):
                return (publish.V1_BLOB if ref.startswith(BASE) else blob).encode()

        with patch.object(publish, "classification", return_value=actual),              patch.object(publish, "archive_member", side_effect=lambda _, run, name, member, **kw: expected[name]),              patch.object(publish, "get", side_effect=[
                 {"jobs": jobs, "total_count": len(jobs)}, {"artifacts": [], "total_count": 0}]),              patch.dict(os.environ, {"APPROVED_FULL_WORKFLOW": approval if approval is not None else f"{BASE}:{HEAD}:{blob}"}):
            return publish.validate_run(COMPLETED, SUBJECT, Repo(), allow_light=route == "LIGHT")

    def test_v1_v2_full_light_and_no_fallback(self):
        for version in (1, 2):
            for route in ("FULL", "LIGHT"):
                with self.subTest(version=version, route=route):
                    if version == 1:
                        compat = self.summary | {"backend_unique_PASS": 2938}
                        self.assertEqual(self.validate_run(version, route, summary=compat), route)
                    else:
                        self.assertEqual(self.validate_run(version, route), route)
        with self.assertRaisesRegex(ValueError, "lacks an exact protected approval"):
            self.validate_run(2, "FULL", approval="")
        with self.assertRaisesRegex(ValueError, "No verifier"):
            self.validate_run(2, "FULL", blob="e" * 40)
        with self.assertRaisesRegex(ValueError, "jobs are missing"):
            self.validate_run(2, "FULL", jobs=jobs_for("FULL"))
        with self.assertRaisesRegex(ValueError, "summary differs"):
            self.validate_run(2, "FULL", summary=self.summary | {"T2_PASS": 99})

    def test_rollback_to_v1_requires_new_exact_approval(self):
        class Rollback:
            def git(self, command, ref):
                return (publish.V2_BLOB if ref.startswith(BASE) else publish.V1_BLOB).encode()

        self.assertEqual(publish.require_trusted_workflow(
            Rollback(), BASE, HEAD, f"{BASE}:{HEAD}:{publish.V1_BLOB}"), publish.V1_BLOB)
        with self.assertRaisesRegex(ValueError, "lacks an exact protected approval"):
            publish.require_trusted_workflow(Rollback(), BASE, HEAD, f"{BASE}:{HEAD}:{publish.V2_BLOB}")

    def test_v2_rejects_extra_jobs_wrong_attempt_and_canceled_lane(self):
        for mutate in (
            lambda jobs: jobs.append(copy.deepcopy(jobs[0])),
            lambda jobs: jobs[0].update(run_attempt=1),
            lambda jobs: next(j for j in jobs if j["name"] == "backend-security").update(conclusion="cancelled"),
            lambda jobs: next(j for j in jobs if j["name"] == "backend-security").update(steps=[]),
        ):
            jobs = self.v2_jobs("FULL")
            mutate(jobs)
            with self.assertRaises(ValueError):
                publish.validate_jobs(jobs, RUN, "FULL", version=2)
        jobs = self.v2_jobs("LIGHT")
        next(j for j in jobs if j["name"] == "backend-regression").update(conclusion="success")
        with self.assertRaisesRegex(ValueError, "inconsistent with LIGHT"):
            publish.validate_jobs(jobs, RUN, "LIGHT", version=2)

    def validate_four_lane(self, *, adjust=None, adjust_artifacts=None, approval=None,
                           blob=publish.V3_BLOB, route="FULL", allow_light=True):
        actual = {"base": BASE, "merge_base": BASE, "head": HEAD, "tree": TREE,
                  "paths": [{"path": "docs/index.md", "status": "M"}], "route": route}
        receipt = actual | {"static_checks": {"result": "PASS"}}
        identity = evidence.expected_identity(COMPLETED, BASE, HEAD, TREE, SUBJECT["number"], blob)
        lanes = self.four_shards(identity)
        summary = evidence.summarize_shards(lanes, identity)
        job_steps = publish.FULL_V3 if route == "FULL" else publish.LIGHT
        jobs = [{**RUN, "run_id": RUN["id"], "name": name, "status": "completed", "conclusion": "success",
                 "steps": [{"name": step, "status": "completed", "conclusion": "success"}
                           for step in sorted(steps)]}
                for name, steps in job_steps.items()]
        names = {lane: evidence.artifact_name(RUN["id"], RUN["run_attempt"], lane) for lane in lanes}
        entries = {name: ("lane.json", lanes[lane]) for lane, name in names.items()}
        entries["valora-ci-route-2"] = ("valora-ci-route.json", receipt)
        entries[f"backend-node-evidence-{HEAD}"] = ("summary.json", summary)
        if route == "LIGHT":
            # GitHub returns one skipped placeholder per unexpanded matrix, as in CI #811.
            jobs += [
                {**RUN, "run_id": RUN["id"], "name": name, "status": "completed",
                 "conclusion": "skipped", "steps": []}
                for name in (
                    "server-foundation",
                    "backend-regression (${{ matrix.shard }})",
                    "backend-security (${{ matrix.shard }})",
                )
            ]
            entries = {"valora-ci-route-2": ("valora-ci-route.json", receipt)}
        if adjust is not None:
            adjust(jobs, entries, names)

        artifacts, archives = [], {}
        for index, (name, (member, value)) in enumerate(entries.items(), start=1):
            raw = ArchiveTests.archive([(member, json.dumps(value))])
            archives[f"actions/artifacts/{index}/zip"] = raw
            artifacts.append({
                "id": index, "name": name, "expired": False, "size_in_bytes": len(raw),
                "created_at": COMPLETED["run_started_at"], "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
                "workflow_run": {"id": RUN["id"], "repository_id": publish.REPO_ID, "head_sha": HEAD},
            })
        if adjust_artifacts is not None:
            adjust_artifacts(artifacts, names)

        class Repo:
            def commit(self, sha):
                return sha

            def git(self, _, ref):
                return (publish.V1_BLOB if route == "FULL" and ref.startswith(BASE) else blob).encode()

        with (
            patch.object(publish, "classification", return_value=actual),
            patch.object(publish, "request", side_effect=lambda path, _: archives[path]),
            patch.object(publish, "get", side_effect=[
                {"jobs": jobs, "total_count": len(jobs)},
                {"artifacts": artifacts, "total_count": len(artifacts)},
            ]),
            patch.dict(os.environ, {"READ_TOKEN": "stub", "APPROVED_FULL_WORKFLOW":
                                    approval if approval is not None else f"{BASE}:{HEAD}:{blob}"}),
        ):
            return publish.validate_run(COMPLETED, SUBJECT, Repo(), allow_light=allow_light)

    def test_v3_light_accepts_exact_success_and_skipped_matrices(self):
        self.assertEqual(self.validate_four_lane(route="LIGHT"), "LIGHT")

    def test_v3_light_rejects_ineligible_or_incomplete_runs(self):
        with self.assertRaisesRegex(ValueError, "outside the approved scope"):
            self.validate_four_lane(route="LIGHT", allow_light=False)
        with self.assertRaisesRegex(ValueError, "CI jobs are missing"):
            self.validate_four_lane(route="LIGHT", adjust=lambda jobs, *_: jobs.pop())

        def remove_security_scan(jobs, *_):
            backend = next(job for job in jobs if job["name"] == "backend")
            backend["steps"] = [step for step in backend["steps"]
                                if step["name"] != "Run security policy and secret scan"]

        with self.assertRaisesRegex(ValueError, "Required step backend/Run security"):
            self.validate_four_lane(route="LIGHT", adjust=remove_security_scan)

        with self.assertRaisesRegex(ValueError, "inconsistent with LIGHT"):
            self.validate_four_lane(
                route="LIGHT", adjust=lambda jobs, *_: jobs[-1].update(conclusion="success")
            )

    def test_v3_full_requires_exact_protected_blob_and_all_jobs(self):
        self.assertEqual(self.validate_four_lane(), "FULL")
        with self.assertRaisesRegex(ValueError, "lacks an exact protected approval"):
            self.validate_four_lane(approval=f"{BASE}:{HEAD}:{publish.V2_BLOB}")
        with self.assertRaisesRegex(ValueError, "No verifier for the exact CI workflow blob"):
            self.validate_four_lane(blob="d" * 40)
        with self.assertRaisesRegex(ValueError, "CI jobs are missing"):
            self.validate_four_lane(adjust=lambda jobs, *_: jobs.pop())

        def skip_chromium(jobs, *_):
            security = next(job for job in jobs if job["name"] == "backend-security (b)")
            preflight = next(step for step in security["steps"] if step["name"] == "Preflight Chromium startup")
            preflight["conclusion"] = "skipped"

        with self.assertRaisesRegex(ValueError, "backend-security .*Preflight Chromium startup"):
            self.validate_four_lane(adjust=skip_chromium)

    def test_v3_full_rejects_incomplete_or_mismatched_archives(self):
        def wrong_attempt(_, entries, names):
            lane = entries[names["security-a"]][1]
            lane["identity"] = lane["identity"] | {"attempt": 1}

        def wrong_summary(_, entries, _names):
            entries[f"backend-node-evidence-{HEAD}"][1]["B2_lanes"]["opponent"] = True

        def windows_runtime(_, entries, names):
            for name in names.values():
                entries[name][1]["environment"]["os"] = "Windows"

        for error, adjust in (
            ("backend shard artifact", lambda _, entries, names: entries.pop(names["security-a"])),
            ("backend shard artifact", lambda _, entries, names: entries.update({
                "valora-backend-42-2-security": entries[names["security-a"]],
            })),
            ("trusted pipeline identity", wrong_attempt),
            ("summary differs", wrong_summary),
            ("Ubuntu runner contract", windows_runtime),
        ):
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.validate_four_lane(adjust=adjust)

    def test_v3_full_rejects_duplicate_expired_or_corrupt_shard_archive(self):
        def duplicate(artifacts, shard):
            artifacts.append(shard.copy())

        for error, change in (
            ("backend shard artifact", duplicate),
            ("Missing or ambiguous artifact", lambda _, shard: shard.update(expired=True)),
            ("Artifact digest mismatch", lambda _, shard: shard.update(digest="sha256:wrong")),
        ):
            def adjust(artifacts, names):
                shard = next(artifact for artifact in artifacts if artifact["name"] == names["security-b"])
                change(artifacts, shard)

            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                self.validate_four_lane(adjust_artifacts=adjust)


class ArchiveTests(unittest.TestCase):
    @staticmethod
    def archive(entries):
        result = io.BytesIO()
        with zipfile.ZipFile(result, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, value in entries:
                archive.writestr(name, value)
        return result.getvalue()

    def read_member(self, raw, *, single=True, override=None, duplicate=False):
        artifact = {"name": "lane", "expired": False, "id": 88, "size_in_bytes": len(raw),
                    "created_at": COMPLETED["run_started_at"], "digest": "sha256:" + hashlib.sha256(raw).hexdigest(),
                    "workflow_run": {"id": RUN["id"], "repository_id": publish.REPO_ID, "head_sha": HEAD}}
        artifact.update(override or {})
        with patch.object(publish, "request", return_value=raw), patch.dict(os.environ, {"READ_TOKEN": "stub"}):
            return publish.archive_member([artifact] * (2 if duplicate else 1), COMPLETED, "lane", "lane.json",
                                          single=single)

    def test_archive_binding_hash_and_members(self):
        good = self.archive([("lane.json", "{}")])
        self.assertEqual(self.read_member(good), {})
        for overrides in ({"digest": "sha256:wrong"}, {"created_at": "2026-01-01T09:59:59Z"},
                          {"workflow_run": {"id": 99, "repository_id": publish.REPO_ID, "head_sha": HEAD}}):
            with self.assertRaises(ValueError):
                self.read_member(good, override=overrides)
        with self.assertRaises(ValueError):
            self.read_member(good, duplicate=True)
        link = zipfile.ZipInfo("a.json")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for other in ("../outside.json", "/absolute.json", "nested/file.json", "extra.json", link):
            with self.subTest(other=other), self.assertRaises(ValueError):
                self.read_member(self.archive([("lane.json", "{}"), (other, "{}")]))
        for body in ('{"same":1,"same":2}', '{"float":NaN}', '"' + "x" * publish.MAX_ARCHIVE + '"'):
            with self.assertRaises(ValueError):
                self.read_member(self.archive([("lane.json", body)]))


if __name__ == "__main__":
    unittest.main()
