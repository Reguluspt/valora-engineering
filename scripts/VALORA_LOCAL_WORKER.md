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

This first release is deliberately opt-in. The ledger records worker wall timestamps, queue timing and actual observed turn identity. The ledger also records native wake-token counters and account quota snapshots before and after the worker and wake. Include dispatch-turn usage and externally measured start quota in the task cost ledger. Historical pilots show zero main usage while a worker executes. Account quota is shared and rounded; the script does not attribute account quota by itself. Do not claim guard, native runtime, or reboot recovery certification from synthetic unit tests alone.
