import importlib.util
import io
import json
import tempfile
import unittest
import subprocess
import sys
from unittest.mock import Mock, patch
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

    def test_cli_preflight_errors_are_json_without_sensitive_values(self):
        with tempfile.TemporaryDirectory() as d:
            contract = Path(d) / "contract.json"
            cases = [
                ("", [], "OPT_IN_REQUIRED"),
                ("{secret-value", ["--execute"], "CONTRACT_UNREADABLE"),
                ('{"task_id": "secret-value", "run_id": []}', ["--execute"], "PREFLIGHT_REJECTED"),
                ('{"task_id": "T", "run_id": "R", "uuid": "invalid"}',
                 ["--execute"], "PREFLIGHT_REJECTED"),
            ]
            for content, opts, code in cases:
                with self.subTest(code=code):
                    contract.write_text(content)
                    result = subprocess.run([sys.executable, "-B", workflow.__file__, str(contract), *opts],
                                            capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(json.loads(result.stderr)["error"]["code"], code)
                    self.assertNotIn("secret-value", result.stderr)
                    self.assertEqual(list(Path(d).iterdir()), [contract])

    def test_worker_session_tolerates_mixed_windows_log_without_rewriting_it(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "worker.log"
            native = b'{"sessionID":"ses_one"}\r\n'
            for content, expected in (
                (native + b'Windows stderr \xff\r\n', "ses_one"),
                (native + b'{"sessionID":"ses_two"}\n', "UNKNOWN"),
                (b'{"sessionID":"bad\xff"}\n{"sessionID":41}\n', "UNKNOWN"),
            ):
                with self.subTest(expected=expected):
                    log.write_bytes(content)
                    before = workflow.hashlib.sha256(log.read_bytes()).digest()
                    self.assertEqual(workflow.worker_session(log), expected)
                    self.assertEqual(workflow.hashlib.sha256(log.read_bytes()).digest(), before)

    def test_quota_rpc_responses_and_process_cleanup(self):
        limits = {"primary": {"usedPercent": 10}, "secondary": {"usedPercent": 25}}
        for response, expected in (
            ({"id": 2, "result": {"rateLimits": limits}}, "OBSERVED"),
            ({"id": 2, "result": {"rateLimits": {"primary": limits["primary"]}}}, "UNKNOWN"),
            ({"id": 2, "error": {"code": -1}}, "UNKNOWN"),
            ({"id": 2, "result": {"rateLimits": {**limits, "primary": {"usedPercent": True}}}}, "UNKNOWN"),
            (None, "UNKNOWN"),
        ):
            with self.subTest(response=response):
                replies = [{"id": 1, "result": {"initialized": True}}]
                if response:
                    replies.append(response)
                process = Mock()
                process.stdout = io.StringIO("".join(json.dumps(reply) + "\n" for reply in replies))
                with patch.object(workflow.subprocess, "Popen", return_value=process):
                    quota = workflow.read_quota(Path("codex.exe"))
                self.assertEqual(quota["status"], expected)
                if expected == "OBSERVED":
                    self.assertEqual(quota["primary"], limits["primary"])
                    self.assertEqual(quota["secondary"], limits["secondary"])
                methods = [json.loads(call.args[0])["method"] for call in process.stdin.write.call_args_list]
                self.assertEqual(methods, ["initialize", "initialized", "account/rateLimits/read"])
                process.terminate.assert_called_once()
                process.wait.assert_called_once_with(timeout=5)
                process.stdin.close.assert_called_once()
                self.assertTrue(process.stdout.closed)

    def test_quota_timeout_kills_child_when_termination_does_not_finish(self):
        process = Mock()
        process.stdout = io.StringIO()
        process.wait.side_effect = [subprocess.TimeoutExpired("codex.exe", 5), 0]
        with patch.object(workflow.subprocess, "Popen", return_value=process), \
             patch.object(workflow.queue.Queue, "get", side_effect=workflow.queue.Empty):
            self.assertEqual(workflow.read_quota(Path("codex.exe")), {"status": "UNKNOWN"})
        process.terminate.assert_called_once()
        process.kill.assert_called_once()
        self.assertEqual(process.wait.call_count, 2)
        process.stdin.close.assert_called_once()

    def test_quota_broken_stdin_returns_unknown_and_joins_reader(self):
        process = Mock()
        process.stdin.flush.side_effect = BrokenPipeError
        process.stdin.close.side_effect = BrokenPipeError
        with patch.object(workflow.subprocess, "Popen", return_value=process), \
             patch.object(workflow.threading, "Thread") as reader:
            self.assertEqual(workflow.read_quota(Path("codex.exe")), {"status": "UNKNOWN"})
        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(timeout=5)
        process.stdin.close.assert_called_once()
        reader.return_value.join.assert_called_once_with(timeout=5)

    def test_end_to_end_synthetic_worker_and_duplicate_reservation(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            root = folder / "git"
            root.mkdir()
            evidence = folder / "evidence"
            evidence.mkdir()
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            (root / "test.py").write_text("old")
            (root / "outside.py").write_text("original")
            subprocess.run(["git", "-C", str(root), "add", "test.py", "outside.py"], check=True)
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
            lock = root / ".git" / "valora-local-worker.lock"
            prior = evidence / "OLDER.json"
            worker_runs, wakes = [], []
            competing_log = folder / "competing.jsonl"
            competing_rows = [*rows[:-1], {**rows[-1], "payload": {
                **rows[-1]["payload"], "last_agent_message": "DISPATCH-COMPETING"}}]
            competing_log.write_text("".join(json.dumps(row) + "\n" for row in competing_rows))
            competing_contract = evidence / "competing-contract.json"
            competing_contract.write_text(json.dumps({
                **c, "run_id": "COMPETING", "desktop_log": str(competing_log),
                "receipt": "competing-receipt.json"}))

            def verify_refusal(code, file):
                before = file.read_bytes()
                with self.assertRaises(workflow.PreflightError) as raised:
                    workflow.run(contract, True)
                self.assertEqual(raised.exception.code, code)
                self.assertEqual(file.read_bytes(), before)
                self.assertFalse((evidence / "R.json").exists())
                self.assertEqual(worker_runs, [])
                self.assertEqual(wakes, [])

            original = subprocess.run
            def fake_run(args, **kwargs):
                if args[0] == str(worker):
                    worker_runs.append(c["run_id"])
                    if c["run_id"] == "WORKER-TIMEOUT":
                        raise subprocess.TimeoutExpired(args, 5)
                    if c["run_id"] == "R":
                        with self.assertRaises(workflow.PreflightError) as raised:
                            workflow.run(competing_contract, True)
                        self.assertEqual(raised.exception.code, "WORKTREE_LOCKED")
                        self.assertFalse((evidence / "COMPETING.json").exists())
                    if c["run_id"] == "OUTSIDE":
                        (root / "outside.py").write_text("out of scope")
                    (root / "test.py").write_text("new")
                    kwargs["stdout"].write(b'{"sessionID":"ses_native"}\nWindows stderr \xff\n')
                    (evidence / "receipt.json").write_text(json.dumps({
                        "task_id": "T", "run_id": c["run_id"], "baseline": base, "status": "PASS",
                        "changed_paths": ["test.py"], "summary": "test passed"}))
                    return subprocess.CompletedProcess(args, 0)
                if args[0] == str(codex):
                    wakes.append(args[-1])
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
            read_quota = workflow.read_quota
            quota_process = Mock()
            quota_process.stdout = io.StringIO()
            quota_process.stdin.flush.side_effect = BrokenPipeError
            quota_process.stdin.close.side_effect = BrokenPipeError

            def read_quota_with_broken_pipe_after_wake(codex_path):
                if not wakes:
                    return {"status": "UNKNOWN"}
                with patch.object(workflow.subprocess, "Popen", return_value=quota_process):
                    return read_quota(codex_path)

            with patch.object(workflow.subprocess, "run", side_effect=fake_run), \
                 patch.object(workflow, "read_quota", return_value={"status": "UNKNOWN"}):
                lock.write_text("lock retained after interruption")
                verify_refusal("WORKTREE_LOCKED", lock)
                lock.unlink()  # Fixture cleanup only.

                legacy = {"task_id": "T", "run_id": "OLDER"}
                for state in ("RESERVED", "WORKER_ENDED", "QUEUE_PENDING", "QUEUE_SENT_UNVERIFIED",
                              "HOLD", "unexpected"):
                    with self.subTest(state=state):
                        prior.write_text(json.dumps({**legacy, "state": state}))
                        verify_refusal("LEDGER_UNRESOLVED", prior)
                        self.assertFalse(lock.exists())
                prior.write_text(json.dumps({**legacy, "run_id": "wrong", "state": "RESERVED"}))
                verify_refusal("LEDGER_IDENTITY_INVALID", prior)
                prior.write_text('{"task_id":"T"')
                verify_refusal("LEDGER_UNREADABLE", prior)
                prior.write_text(json.dumps({**legacy, "state": "WAKE_COMPLETED"}))
                (evidence / "metadata.json").write_text('{"state":"HOLD","note":"not a ledger"}')

                with patch.object(workflow, "read_quota", side_effect=read_quota_with_broken_pipe_after_wake), \
                     patch.object(sys, "argv", ["coordinator", str(contract), "--execute"]), \
                     patch.object(sys, "stdout", io.StringIO()) as stdout, \
                     patch.object(sys, "stderr", io.StringIO()) as stderr:
                    self.assertEqual(workflow.main(), 0)
                    self.assertEqual(stderr.getvalue(), "")
                    result = json.loads(stdout.getvalue())
                self.assertEqual(result["state"], "WAKE_COMPLETED")
                self.assertEqual(result["wake_turn"], "new")
                self.assertEqual(result["worker_session"], "ses_native")
                self.assertEqual(result["quota_after_wake"], {"status": "UNKNOWN"})
                self.assertEqual(json.loads((evidence / "R.json").read_text()), result)
                self.assertFalse(lock.exists())
                quota_process.stdin.close.assert_called_once()
                with patch.object(sys, "argv", ["coordinator", str(contract), "--execute"]), \
                     patch.object(sys, "stdout", io.StringIO()) as stdout, \
                     patch.object(sys, "stderr", io.StringIO()) as stderr:
                    self.assertEqual(workflow.main(), 2)
                    self.assertEqual(stdout.getvalue(), "")
                    self.assertEqual(json.loads(stderr.getvalue())["error"]["code"], "RUN_ID_EXISTS")

                def prepare(run_id):
                    (root / "test.py").write_text("old")
                    log.unlink()
                    rows[-1]["payload"]["last_agent_message"] = "DISPATCH-" + run_id
                    append(rows)
                    c["run_id"] = run_id
                    receipt = evidence / "receipt.json"
                    receipt.unlink(missing_ok=True)
                    contract.write_text(json.dumps(c))

                prepare("OUTSIDE")
                result = workflow.run(contract, True)
                self.assertEqual(result["worker_status"], "BLOCKED")
                self.assertIn("outside scope", result["error"])
                self.assertIn("ended with BLOCKED", wakes[-1])
                (root / "outside.py").write_text("original")  # Restore the fixture.

                prepare("TIMEOUT")
                result = workflow.run(contract, True)
                self.assertEqual(result["state"], "HOLD")
                self.assertTrue(lock.is_file())
                self.assertEqual(json.loads((evidence / "TIMEOUT.json").read_text())["state"], "HOLD")

                # Model an isolated worktree after manual reconciliation of the synthetic queue.
                lock.unlink()
                (evidence / "TIMEOUT.json").unlink()
                prepare("WORKER-TIMEOUT")
                before_wakes = len(wakes)
                result = workflow.run(contract, True)
                self.assertEqual(result["state"], "HOLD")
                self.assertEqual(result["worker_status"], "WRITER_UNVERIFIED")
                self.assertEqual(len(wakes), before_wakes)
                self.assertTrue(lock.is_file())
                self.assertEqual(json.loads((evidence / "WORKER-TIMEOUT.json").read_text())["state"], "HOLD")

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
