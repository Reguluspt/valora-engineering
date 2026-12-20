import importlib.util
import json
import tempfile
import unittest
import subprocess
from unittest.mock import patch
from pathlib import Path

spec = importlib.util.spec_from_file_location("workflow", Path(__file__).parents[1] / "valora_local_worker.py")
workflow = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workflow)


class LocalWorkerTests(unittest.TestCase):
    def test_required_identity(self):
        workflow.validate_identifiers({"company": "THIEN-THANH", "hash": "abc"},
                                      {"company": "THIEN-THANH", "hash": "abc"})
        for values in ({"company": "THIEN-THANH"}, {"company": "OTHER", "hash": "abc"}):
            with self.assertRaises(ValueError):
                workflow.validate_identifiers(values, {"company": "THIEN-THANH", "hash": "abc"})

    def test_receipt_identity_and_scope(self):
        c = {"task_id": "T", "run_id": "R", "baseline": "sha"}
        receipt = {**c, "status": "PASS", "changed_paths": ["test.py"], "summary": "tests pass"}
        self.assertEqual(workflow.evaluate_receipt(receipt, c, ["test.py"]), "PASS")
        for bad in (None, {**receipt, "run_id": "stale"}, {**receipt, "changed_paths": []},
                    {**receipt, "changed_paths": [{}]}, {**receipt, "status": []}):
            with self.assertRaises(ValueError):
                workflow.evaluate_receipt(bad, c, ["test.py"])

    def test_dispatch_requires_completed_correct_thread(self):
        rows = [
            {"type": "session_meta", "payload": {"id": "id", "originator": "Codex Desktop"}},
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "turn"}},
            {"type": "turn_context", "payload": {"model": "gpt-6.2-sol", "effort": "medium"}},
            {"type": "event_msg", "payload": {"type": "task_complete", "turn_id": "turn",
                                               "last_agent_message": "DISPATCH-R"}},
        ]
        workflow.check_thread(rows, "id", "turn", "DISPATCH-R", "gpt-6.2-sol", "medium")
        for bad in (rows[:-1], rows + [{"type": "event_msg", "payload":
                {"type": "task_started", "turn_id": "other"}}]):
            with self.assertRaises(ValueError):
                workflow.check_thread(bad, "id", "turn", "DISPATCH-R", "gpt-6.2-sol", "medium")
        with self.assertRaises(ValueError):
            workflow.check_thread(rows, "wrong", "turn", "DISPATCH-R", "gpt-6.2-sol", "medium")

    def test_wake_requires_queue_identity_route_and_substantive_final(self):
        c = {"task_id": "T", "run_id": "R", "dispatch_turn": "old",
             "model": "gpt-6.2-sol", "effort": "medium"}
        rows = [
            {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "new",
                "turn_attribution": {"turn_trigger": "queue"}}},
            {"type": "turn_context", "payload": {"model": c["model"], "effort": c["effort"]}},
            {"type": "event_msg", "payload": {"type": "user_message",
                "message": "Worker T / R ended with PASS."}},
            {"type": "event_msg", "payload": {"type": "task_complete",
                "turn_id": "new", "last_agent_message": "TEST ACCEPT"}},
        ]
        self.assertEqual(workflow.verify_wake(rows, c, 0), "new")
        self.assertEqual(workflow.wake_observation(rows + [{"payload": None}], c, 0)["end"], 4)
        for index, field in ((0, "turn_attribution"), (3, "last_agent_message")):
            bad = [{**row, "payload": {**row["payload"]}} for row in rows]
            bad[index]["payload"][field] = None
            with self.assertRaises(ValueError):
                workflow.verify_wake(bad, c, 0)
        self.assertIsNone(workflow.verify_wake(rows[:-1], c, 0))
        self.assertIsNone(workflow.verify_wake(rows[:2] + rows[3:], c, 0))
        with self.assertRaises(ValueError):
            workflow.verify_wake(rows, {**c, "effort": "high"}, 0)

    def test_path_escape_and_explicit_opt_in(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with self.assertRaises(ValueError):
                workflow.safe_path(root, "../outside")
            contract = root / "contract.json"
            contract.write_text(json.dumps({}))
            with self.assertRaisesRegex(ValueError, "Explicit"):
                workflow.run(contract, False)

    def test_end_to_end_synthetic_worker_and_duplicate_reservation(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            root = folder / "git"
            root.mkdir()
            evidence = folder / "evidence"
            evidence.mkdir()
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / "test.py").write_text("old")
            subprocess.run(["git", "-C", str(root), "add", "test.py"], check=True)
            subprocess.run(["git", "-C", str(root), "-c", "user.name=Test",
                            "-c", "user.email=test@example.invalid", "commit", "-qm", "base"], check=True)
            base = workflow.git(root, "rev-parse", "HEAD")
            uuid = "00000000-0000-0000-0000-000000000001"
            log = folder / "rollout.jsonl"
            rows = [
                {"type": "session_meta", "payload": {"id": uuid, "originator": "Codex Desktop"}},
                {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "old"}},
                {"type": "turn_context", "payload": {"model": "gpt-6.2-sol", "effort": "medium"}},
                {"type": "event_msg", "payload": {"type": "task_complete", "turn_id": "old",
                                                  "last_agent_message": "DISPATCH-R"}},
            ]
            def append(records):
                with log.open("a") as f:
                    for row in records:
                        f.write(json.dumps(row) + "\n")
            append(rows)
            assignment = evidence / "assignment"
            assignment.write_text("synthetic")
            worker, codex = folder / "worker.exe", folder / "codex.exe"
            worker.touch()
            codex.touch()
            c = {"task_id": "T", "run_id": "R", "uuid": uuid, "baseline": base,
                 "worker_model": workflow.MODEL, "model": "gpt-6.2-sol", "effort": "medium",
                 "timeout_seconds": 5, "worktree": str(root), "evidence_dir": str(evidence),
                 "allowed_paths": ["test.py"], "assignment": "assignment",
                 "assignment_sha256": workflow.hashlib.sha256(assignment.read_bytes()).hexdigest(),
                 "receipt": "receipt.json", "identifiers": {"company": "A"},
                 "authoritative_identifiers": {"company": "A"}, "desktop_log": str(log),
                 "dispatch_turn": "old", "worker_exe": str(worker), "codex_exe": str(codex)}
            contract = evidence / "contract.json"
            contract.write_text(json.dumps(c))
            (root / ".git" / "info" / "exclude").write_text("ignored.py\n")
            (root / "ignored.py").write_text("ignored")
            for changes, message in (
                ({"receipt": "R.json"}, "collision"),
                ({"receipt": "R.worker.log"}, "collision"),
                ({"allowed_paths": ["ignored.py"]}, "tracked regular file"),
                ({"worktree": "git"}, "absolute"),
                ({"timeout_seconds": True}, "invalid timeout"),
            ):
                contract.write_text(json.dumps({**c, **changes}))
                with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                    workflow.run(contract, True)
            contract.write_text(json.dumps(c))
            original = subprocess.run
            def fake_run(args, **kwargs):
                if args[0] == str(worker):
                    (root / "test.py").write_text("new")
                    (evidence / "receipt.json").write_text(json.dumps({
                        "task_id": "T", "run_id": c["run_id"], "baseline": base, "status": "PASS",
                        "changed_paths": ["test.py"], "summary": "test passed"}))
                    return subprocess.CompletedProcess(args, 0)
                if args[0] == str(codex):
                    if c["run_id"] == "TIMEOUT":
                        raise subprocess.TimeoutExpired(args, 30)
                    append([
                        {"type": "event_msg", "payload": {"type": "task_started", "turn_id": "new",
                            "turn_attribution": {"turn_trigger": "queue"}}},
                        {"type": "turn_context", "payload": {"model": c["model"], "effort": c["effort"]}},
                        {"type": "event_msg", "payload": {"type": "user_message", "message": args[-1]}},
                        {"type": "event_msg", "payload": {"type": "task_complete",
                            "turn_id": "new", "last_agent_message": "ACCEPT"}},
                    ])
                    return subprocess.CompletedProcess(args, 0, "queued", "daemon warning")
                return original(args, **kwargs)
            with patch.object(workflow.subprocess, "run", side_effect=fake_run), \
                 patch.object(workflow, "read_quota", return_value={"status": "UNKNOWN"}):
                result = workflow.run(contract, True)
                self.assertEqual(result["state"], "WAKE_COMPLETED")
                self.assertEqual(result["wake_turn"], "new")
                with self.assertRaises((ValueError, FileExistsError)):
                    workflow.run(contract, True)

                (root / "test.py").write_text("old")
                log.unlink()
                rows[-1]["payload"]["last_agent_message"] = "DISPATCH-TIMEOUT"
                append(rows)
                c["run_id"] = "TIMEOUT"
                (evidence / "receipt.json").unlink()
                contract.write_text(json.dumps(c))
                result = workflow.run(contract, True)
                self.assertEqual(result["state"], "HOLD")
                self.assertTrue((root / ".git" / "valora-local-worker.lock").is_file())
                self.assertEqual(json.loads((evidence / "TIMEOUT.json").read_text())["state"], "HOLD")

    def test_usage_unknown_and_duplicate_snapshots(self):
        counters = dict(input_tokens=4, cached_input_tokens=0, output_tokens=2,
                        reasoning_output_tokens=1, total_tokens=6)
        event = {"payload": {"type": "token_count", "info": {
            "last_token_usage": counters, "total_token_usage": counters}}}
        self.assertEqual(workflow.usage_between([event, event], 0, 2)["updates"], 1)
        counters["output_tokens"] = None
        self.assertEqual(workflow.usage_between([event], 0, 1)["usage"], "UNKNOWN")

    def test_partial_tail(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "events"
            file.write_text('{"type":"valid"}\n{"type":')
            self.assertEqual(workflow.journal(file), [{"type": "valid"}])


if __name__ == "__main__":
    unittest.main()
