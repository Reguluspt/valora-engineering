"""Opt-in local worker orchestration; never deploys or changes Git refs."""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import queue
import threading
import subprocess
import time
from pathlib import Path
from uuid import UUID

MODEL = "opencode-go/deepseek-v4.1-flash"
ALTERNATE = "opencode-go/hy4-flash"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def save(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2), encoding="utf-8")
    temp.replace(path)


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def safe_path(root, name):
    root = root.resolve()
    result = (root / name).resolve()
    require(result.is_relative_to(root), "path outside root")
    return result


def validate_identifiers(values, expected):
    """Expected values come from an independently verified source, not the summary."""
    require(isinstance(values, dict) and isinstance(expected, dict) and expected,
            "missing identifier contract")
    for key, value in expected.items():
        require(value not in (None, "", [], {}), f"empty authoritative identifier {key}")
        require(key in values and type(values[key]) is type(value) and values[key] == value,
                f"identifier mismatch: {key}")


def object_value(value):
    return value if isinstance(value, dict) else {}


def native_text(value):
    return value.strip() if isinstance(value, str) else ""


def journal(path):
    records = []
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                record = json.loads(line)
                if isinstance(record, dict):
                    records.append(record)
            except json.JSONDecodeError:
                continue  # A concurrent append can leave a partial tail.
    return records


def check_thread(records, uuid, turn, marker, model, effort):
    records = [{**row, "payload": object_value(row.get("payload"))}
               for row in records if isinstance(row, dict)]
    meta = next((r["payload"] for r in records if r.get("type") == "session_meta"), {})
    require(meta.get("id") == uuid and meta.get("originator") == "Codex Desktop",
            "wrong Desktop identity")
    starts = [r["payload"] for r in records if r.get("type") == "event_msg"
              and r["payload"].get("type") == "task_started"]
    require(starts and starts[-1].get("turn_id") == turn, "dispatch is not the last turn")
    endings = [r["payload"] for r in records if r.get("type") == "event_msg"
               and r["payload"].get("type") == "task_complete"]
    require(endings and endings[-1].get("turn_id") == turn
            and native_text(endings[-1].get("last_agent_message")) == marker,
            "dispatch not completed")
    contexts = [r["payload"] for r in records if r.get("type") == "turn_context"]
    require(contexts and contexts[-1].get("model") == model
            and contexts[-1].get("effort") == effort, "dispatch route mismatch")


def verify_workspace(root, baseline, allowed, initial=False):
    require(git(root, "rev-parse", "HEAD") == baseline, "baseline changed")
    raw = subprocess.check_output(
        ["git", "-C", str(root), "status", "--porcelain=v1", "-z", "--untracked-files=all"])
    entries = raw.decode("utf-8").split("\0")
    changed = []
    for entry in entries:
        if not entry:
            continue
        require(len(entry) > 3 and entry[:2] == " M", "unexpected Git status")
        name = entry[3:]
        require(name in allowed, "changed path outside scope")
        path = safe_path(root, name)
        require(path.is_file(), "changed file missing")
        changed.append(name)
    require(not initial or not changed, "initial worktree dirty")
    return changed


def evaluate_receipt(receipt, contract, changed):
    require(isinstance(receipt, dict), "missing or invalid receipt")
    for key in ("task_id", "run_id", "baseline"):
        require(receipt.get(key) == contract[key], f"receipt {key} mismatch")
    require(receipt.get("status") in ("PASS", "FAIL", "BLOCKED"), "invalid receipt status")
    paths = receipt.get("changed_paths")
    require(isinstance(paths, list) and all(isinstance(path, str) for path in paths)
            and len(paths) == len(set(paths))
            and sorted(paths) == sorted(changed), "receipt path mismatch")
    require(isinstance(receipt.get("summary"), str) and receipt["summary"].strip(),
            "missing summary")
    return receipt["status"]


def verify_wake(records, contract, after_index):
    observation = wake_observation(records, contract, after_index)
    return observation["turn"] if observation else None


def wake_observation(records, contract, after_index):
    """One observed new queue turn with expected route and substantive final."""
    tail = [{**object_value(row), "payload": object_value(object_value(row).get("payload"))}
            for row in records[after_index:]]
    starts = [x["payload"] for x in tail if x.get("type") == "event_msg"
              and x["payload"].get("type") == "task_started"]
    if not starts:
        return None
    require(len(starts) == 1, "multiple turns after queue")
    started = starts[0]
    turn_id = started.get("turn_id")
    require(turn_id and object_value(started.get("turn_attribution")).get("turn_trigger") == "queue",
            "unexpected turn trigger")
    require(turn_id != contract["dispatch_turn"], "dispatch reused")
    marker = f"Worker {contract['task_id']} / {contract['run_id']} ended with "
    messages = [x["payload"] for x in tail if x.get("type") == "event_msg"
                and x["payload"].get("type") == "user_message"]
    # Native rollout versions may encode user text in response_item instead.
    texts = [str(x.get("message", "")) for x in messages]
    texts += [str(x["payload"].get("content", "")) for x in tail
              if x.get("type") == "response_item" and x["payload"].get("role") == "user"]
    if not any(marker in text for text in texts):
        return None
    contexts = [x["payload"] for x in tail if x.get("type") == "turn_context"]
    if not contexts:
        return None
    require(contexts[-1].get("model") == contract["model"]
            and contexts[-1].get("effort") == contract["effort"], "wake route mismatch")
    finals = [x["payload"] for x in tail if x.get("type") == "event_msg"
              and x["payload"].get("type") == "task_complete"]
    if not finals:
        return None
    final = finals[-1]
    require(final.get("turn_id") == turn_id and native_text(final.get("last_agent_message")),
            "missing substantive final")
    return {"turn": turn_id, "model": contexts[-1]["model"], "effort": contexts[-1]["effort"],
            "end": after_index + max(i for i, row in enumerate(tail)
                                      if row["payload"] is final) + 1}


def read_quota(codex):
    """Native account-wide quota, no model turn. Unavailable measurements stay UNKNOWN."""
    try:
        process = subprocess.Popen([str(codex), "app-server", "--stdio"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    except OSError:
        return {"status": "UNKNOWN"}
    responses = queue.Queue()
    def receive():
        for line in process.stdout:
            try:
                responses.put(json.loads(line))
            except ValueError:
                continue
    threading.Thread(target=receive, daemon=True).start()
    def send(value):
        process.stdin.write(json.dumps(value) + "\n")
        process.stdin.flush()
    def result(identifier):
        until = time.monotonic() + 10
        while time.monotonic() < until:
            value = responses.get(timeout=max(0.01, until - time.monotonic()))
            if object_value(value).get("id") == identifier:
                return object_value(value.get("result"))
        return {}
    try:
        send({"id": 1, "method": "initialize",
              "params": {"clientInfo": {"name": "valora-local-worker", "version": "1.0"}}})
        if not result(1):
            return {"status": "UNKNOWN"}
        send({"method": "initialized"})
        send({"id": 2, "method": "account/rateLimits/read"})
        limits = object_value(result(2).get("rateLimits"))
        if not limits:
            return {"status": "UNKNOWN"}
        # Persist only the account-wide measurement, not identity or balances.
        return {"status": "OBSERVED", "at": time.time(),
                "primary": limits.get("primary"), "secondary": limits.get("secondary")}
    except (OSError, ValueError, queue.Empty):
        return {"status": "UNKNOWN"}
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def usage_between(records, start, end):
    # Native last_token_usage is per request; cached and reasoning are subsets.
    totals = {key: 0 for key in ("input_tokens", "cached_input_tokens",
              "output_tokens", "reasoning_output_tokens", "total_tokens")}
    count = 0
    previous_total = None
    for value in records[start:end]:
        p = object_value(object_value(value).get("payload"))
        if p.get("type") != "token_count":
            continue
        info = object_value(p.get("info"))
        last = object_value(info.get("last_token_usage"))
        if any(type(last.get(key)) is not int or last[key] < 0 for key in totals):
            return {"updates": count, "usage": "UNKNOWN"}
        current_total = info.get("total_token_usage")
        if isinstance(current_total, dict):
            if current_total == previous_total:
                continue
            previous_total = current_total
        for key in totals:
            totals[key] += last[key]
        count += 1
    return {"updates": count, **totals} if count else {"updates": 0, "usage": "UNKNOWN"}


def run(contract_path, apply):
    c = load(contract_path)
    require(apply, "Explicit --execute required after automation is certified")
    for field in ("task_id", "run_id"):
        require(re.fullmatch(r"[A-Za-z0-9_-]{1,96}", c[field]), f"invalid {field}")
    require(str(UUID(c["uuid"])) == c["uuid"], "invalid UUID")
    require(re.fullmatch(r"[0-9a-f]{40}", c["baseline"]), "invalid baseline")
    require(c["worker_model"] in {MODEL, ALTERNATE}, "worker model not allowed")
    require(c["model"] == "gpt-6.2-sol" and c["effort"] in {"medium", "high", "xhigh"},
            "invalid primary route")
    require(type(c["timeout_seconds"]) is int and 1 <= c["timeout_seconds"] <= 7200,
            "invalid timeout")
    require(type(c.get("wake_timeout_seconds", 180)) is int
            and 1 <= c.get("wake_timeout_seconds", 180) <= 1800, "invalid wake timeout")
    for field in ("worktree", "evidence_dir", "desktop_log", "worker_exe", "codex_exe"):
        require(Path(c[field]).is_absolute(), f"{field} must be absolute")
    root, evidence = Path(c["worktree"]).resolve(), Path(c["evidence_dir"]).resolve()
    require(root.is_dir() and evidence.is_dir() and not evidence.is_relative_to(root)
            and not root.is_relative_to(evidence),
            "invalid isolated roots")
    require(git(root, "rev-parse", "--show-toplevel").replace("\\", "/").lower()
            == str(root).replace("\\", "/").lower(), "wrong worktree")
    allowed = c["allowed_paths"]
    require(isinstance(allowed, list) and allowed
            and all(isinstance(name, str) for name in allowed)
            and len(set(allowed)) == len(allowed),
            "invalid allowed paths")
    for name in allowed:
        path = root / name
        require(name and not Path(name).anchor and chr(92) not in name
                and Path(name).as_posix() == name and ".." not in Path(name).parts
                and path.resolve() == path and path.is_file()
                and not any(parent.is_symlink() or parent.is_junction()
                            for parent in (path, *path.parents) if parent.is_relative_to(root)),
                "invalid allowed path")
        entry = git(root, "--literal-pathspecs", "ls-tree", "-z", "HEAD", "--", name)
        require(entry.startswith(("100644 blob ", "100755 blob "))
                and entry.partition("\t")[2] == name + "\0", "allowed path is not a tracked regular file")
    assignment = safe_path(evidence, c["assignment"])
    require(hashlib.sha256(assignment.read_bytes()).hexdigest() == c["assignment_sha256"],
            "assignment hash mismatch")
    receipt_path = safe_path(evidence, c["receipt"])
    ledger = evidence / (c["run_id"] + ".json")
    worker_log = evidence / (c["run_id"] + ".worker.log")
    internal = {ledger, ledger.with_suffix(".tmp"), worker_log}
    require(all(path.resolve() == path for path in internal), "redirected evidence path")
    require(not internal.intersection(
        {receipt_path, assignment, contract_path.resolve(), Path(c["desktop_log"]).resolve(),
         Path(c["worker_exe"]).resolve(), Path(c["codex_exe"]).resolve()}),
        "evidence path collision")
    require(not receipt_path.exists(), "stale receipt")
    validate_identifiers(c["identifiers"], c["authoritative_identifiers"])
    log = Path(c["desktop_log"]).resolve()
    marker = "DISPATCH-" + c["run_id"]
    check_thread(journal(log), c["uuid"], c["dispatch_turn"], marker, c["model"], c["effort"])
    verify_workspace(root, c["baseline"], allowed, initial=True)
    worker = Path(c["worker_exe"]).resolve()
    codex = Path(c["codex_exe"]).resolve()
    require(worker.suffix.lower() == ".exe" and worker.is_file()
            and codex.suffix.lower() == ".exe" and codex.is_file(), "native executable required")
    lock = Path(git(root, "rev-parse", "--absolute-git-dir")) / "valora-local-worker.lock"
    for prior in evidence.glob("*.json"):
        try:
            previous = object_value(load(prior))
        except (ValueError, OSError):
            continue
        if previous.get("task_id") and previous.get("run_id") and prior.stem == previous["run_id"]:
            require(previous.get("state") not in
                    {"RUNNING", "WORKER_ENDED", "QUEUE_PENDING", "QUEUE_SENT_UNVERIFIED", "HOLD"},
                    "unresolved writer or queue in evidence directory")
    with lock.open("x", encoding="utf-8") as stream:
        json.dump({"ledger": str(ledger), "run_id": c["run_id"]}, stream)
    state = {"state": "RESERVED", "task_id": c["task_id"], "run_id": c["run_id"],
             "worker_model": c["worker_model"], "worker_log": str(worker_log)}
    try:
        with ledger.open("x", encoding="utf-8") as stream:
            json.dump(state, stream)
    except OSError:
        lock.unlink()
        raise
    state["state"] = "RUNNING"
    state["quota_before_worker"] = read_quota(codex)
    state["started"] = time.time()
    save(ledger, state)
    status = "BLOCKED"
    try:
        with worker_log.open("xb") as output:
            exit_code = subprocess.run(
                [str(worker), "run", "--standalone", "--model", c["worker_model"],
                 "--format", "json", "--file", str(assignment), "--", "Execute the attached assignment."],
                cwd=root, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                timeout=c["timeout_seconds"], check=False).returncode
        state["worker_exit"] = exit_code
        sessions = {row["sessionID"] for row in journal(worker_log)
                    if native_text(row.get("sessionID"))}
        state["worker_session"] = next(iter(sessions)) if len(sessions) == 1 else "UNKNOWN"
        changed = verify_workspace(root, c["baseline"], allowed)
        state["changed_paths"] = changed
        status = evaluate_receipt(load(receipt_path), c, changed)
        require(exit_code == 0, "worker exit failed")
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        state["error"] = str(exc)
        status = "BLOCKED"
    state.update(state="WORKER_ENDED", worker_status=status, worker_ended=time.time())
    state["quota_after_worker"] = read_quota(codex)
    if "worker_exit" not in state:
        # A timed-out CLI may have descendants. Require manual writer reconciliation.
        state.update(state="HOLD", worker_status="WRITER_UNVERIFIED")
        save(ledger, state)
        return state
    save(ledger, state)
    try:
        records = journal(log)
        check_thread(records, c["uuid"], c["dispatch_turn"], marker, c["model"], c["effort"])
    except (ValueError, OSError) as exc:
        state.update(state="BLOCKED", error=str(exc))
        save(ledger, state)
        lock.unlink()
        return state
    # Persist before sending. On crash or ambiguous outcome PO must reconcile the native queue.
    state["wake_offset"] = len(records)
    state["state"] = "QUEUE_PENDING"
    state["queue_at"] = time.time()
    save(ledger, state)
    message = (f"Worker {c['task_id']} / {c['run_id']} ended with {status}. "
               "Inspect the contract-bound local evidence and perform actual acceptance. "
               "Observe the original scope, next action and STOP.")
    try:
        queued = subprocess.run([str(codex), "queue", "--thread", c["uuid"], "--resume",
                                 "--message", message], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=30)
        state.update(state="QUEUE_SENT_UNVERIFIED", queue_exit=queued.returncode,
                     queue_stdout=queued.stdout, queue_stderr=queued.stderr)
        save(ledger, state)
        deadline = time.monotonic() + c.get("wake_timeout_seconds", 180)
        while time.monotonic() < deadline:
            records = journal(log)
            observed = wake_observation(records, c, state["wake_offset"])
            if observed:
                state.update(state="WAKE_COMPLETED", wake_turn=observed["turn"],
                             wake_model=observed["model"], wake_effort=observed["effort"],
                             wake_completed=time.time(),
                             wake_usage=usage_between(records, state["wake_offset"], observed["end"]))
                break
            time.sleep(1)
        else:
            state.update(state="HOLD", error="queue outcome unverified")
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        state.update(state="HOLD", error=str(exc))
    state["quota_after_wake"] = read_quota(codex)
    save(ledger, state)
    if state["state"] == "WAKE_COMPLETED":
        lock.unlink()
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("contract", type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    print(json.dumps(run(args.contract, args.execute), indent=2))

if __name__ == "__main__":
    main()
