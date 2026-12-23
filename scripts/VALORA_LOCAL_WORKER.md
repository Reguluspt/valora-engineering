# Local OpenCode worker coordinator (V4.1)

This opt-in local script is independent of GitHub Actions and has no PR, merge, CI or reviewer permissions. It must be used only after both V4.1 governance and this automation package are certified and the task authorizes the exact worker. GOV-01 still applies to CI and reviewers.

Use Python 3.12+, trusted local Git, native OpenCode and Codex executables. Use a dedicated worktree at the exact accepted commit, with a clean initial state. The first release supports modification of existing tracked files only. Tasks that add/delete files or need specialized resources use the existing manual handoff until a contract-supported route is available. Keep the evidence directory outside the worktree. The worker's permissions remain those of its native runtime and contract.

Prepare an assignment with an exact task/run identity and independent identifier evidence. The current Codex Desktop session must return a final `DISPATCH-<run_id>` after finishing the dispatch turn. The operator must verify the actual chat UUID and log path. Keep Desktop open. Run:

```powershell
python scripts/valora_local_worker.py C:\path\to\task-contract.json --execute
```

Contract fields:

| Field | Value |
| --- | --- |
| task_id, run_id | Unique bounded task and attempt identifiers |
| uuid, desktop_log, dispatch_turn | Actual native Desktop thread UUID, JSONL rollout and completed turn ID |
| model, effort | gpt-6.2-sol and the approved medium/high/xhigh reasoning |
| worker_model | opencode-go/deepseek-v4.1-flash or opencode-go/hy4-flash |
| worker_exe, codex_exe | Absolute supported native executable paths |
| worktree, baseline | Absolute dedicated Git checkout and exact 40 hex HEAD |
| allowed_paths | Closed list of existing tracked regular files |
| evidence_dir | Absolute private task evidence directory |
| assignment, assignment_sha256, receipt | Relative assignment/receipt names under evidence root and SHA-256 of assignment |
| identifiers, authoritative_identifiers | Typed exact task-required values and independently verified authoritative values |
| timeout_seconds, wake_timeout_seconds | Approved worker and wake limits in seconds |

Worker receipt has task_id, run_id, baseline, status PASS/FAIL/BLOCKED, changed_paths and summary. Worker output is untrusted evidence. The primary must independently inspect diff, test output and current contract, then perform actual acceptance.

Each run uses an exclusive durable ledger. A retry may use a new run only after writer ownership and queue state have been reconciled. An interrupted or ambiguous queue stays pending/unverified; it cannot be automatically resent. A timeout may leave children running, so the operator must prove cleanup before releasing ownership. The script tracks a completed turn triggered by queue and validates its model, effort and task/run message. A CLI exit 0 is insufficient. No automatic wake is guaranteed when Desktop is closed. Any unexpected additional turn or route mismatch is HOLD.

The CLI writes the run result to stdout and returns exit code 0 when it has a result to report. Read `state` and `worker_status` to decide whether the run completed or needs reconciliation. A rejected input or coordinator I/O error writes one JSON object to stderr with `error.code` and `error.message`, and exits 2. For example, `OPT_IN_REQUIRED` reports missing opt-in and `RUN_ID_EXISTS` reports a duplicate. Error messages omit raw contract values.

The worktree lock and the run-named JSON ledger are separate records. New ledgers identify their coordinator in `kind`. Legacy ledgers are recognized by their identity and state or associated worker log. Keep valid unrelated JSON evidence distinct from these records. A run-named JSON file that cannot be read or parsed is treated as a potentially interrupted legacy reservation. Check its identity, contents and provenance before retrying. A prior `RESERVED` state, incomplete identity, or unknown state also requires reconciliation.

To reconcile, retain the lock and ledger as evidence while checking that the worker and any descendants have stopped and checking the native Desktop journal for the queued turn and its outcome. Record those observations and resolve the ledger and ownership under operator authority before attempting a new run. The coordinator does not automatically clear a prior lock or resend a wake.

Worker logs retain the original bytes. Session extraction checks valid UTF-8 JSON records individually, so mixed Windows stderr does not invalidate a separate good record. Missing or conflicting session IDs are recorded as `UNKNOWN`. Receipt validation and native wake verification still apply. Quota snapshots report `OBSERVED` when both windows contain usable percentages, otherwise `UNKNOWN`.

This first release is deliberately opt-in. The ledger records worker wall timestamps, queue timing and actual observed turn identity. The ledger also records native wake-token counters and account quota snapshots before and after the worker and wake. Include dispatch-turn usage and externally measured start quota in the task cost ledger. Historical pilots show zero main usage while a worker executes. Account quota is shared and rounded; the script does not attribute account quota by itself. Do not claim guard, native runtime, or reboot recovery certification from synthetic unit tests alone.
