"""Valora local snapshot helper. No Git, network or automatic restoration."""

from pathlib import Path
from datetime import datetime, timezone
from decimal import Decimal, localcontext
import argparse
import csv
import hashlib
import io
import json
import os
import re
import sys
import uuid


MAX_FILE_BYTES = 8 * 1024 * 1024
UNPRICED_COSTS = {"", "UNKNOWN", "N/A"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode()


def safe(path):
    for node in (path, *path.parents):
        require(
            not node.is_symlink() and not getattr(node, "is_junction", lambda: False)(),
            "Link or junction in snapshot path",
        )
    return path


def read(path):
    safe(path)
    require(path.is_file(), "Missing or non-regular " + path.name)
    with path.open("rb") as file:
        data = file.read(MAX_FILE_BYTES + 1)
    require(len(data) <= MAX_FILE_BYTES, "Oversized " + path.name)
    return data


def write(path, data):
    with safe(path).open("xb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON field")
        result[key] = value
    return result


def parse(data):
    obj = json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique)
    require(isinstance(obj, dict), "JSON object required")
    return obj


def task_id(active):
    task = active["task_id"]
    require(re.fullmatch(r"VALORA[-_][A-Za-z0-9_-]{1,90}", task), "Invalid task ID")
    return task


def inputs(root):
    mg = root / "Management"
    active = read(mg / "ACTIVE_TASK.json")
    task = task_id(parse(active))
    return {
        "ACTIVE_TASK.json": active,
        "TASK_STATE.json": read(root / "Tasks" / task / "TASK_STATE.json"),
        "COST_LEDGER.csv": read(mg / "COST_LEDGER.csv"),
    }


def summary(files):
    task = task_id(parse(files["ACTIVE_TASK.json"]))
    state = parse(files["TASK_STATE.json"])
    require(task_id(state) == task, "Task mismatch")
    for field in (
        "contract",
        "authority",
        "git",
        "pending",
        "blocker",
        "next",
        "stop",
        "checked_at",
        "evidence",
        "agents",
        "lessons",
    ):
        require(
            field in state and state[field] is not None and state[field] != "",
            "Missing " + field,
        )
    checked_at = state["checked_at"]
    require(isinstance(checked_at, str), "Invalid check timestamp")
    require(
        datetime.fromisoformat(checked_at).utcoffset() is not None,
        "Check timestamp requires a time zone",
    )
    rows = csv.DictReader(
        io.StringIO(files["COST_LEDGER.csv"].decode("utf-8-sig"), newline=""),
        strict=True,
    )
    fields = rows.fieldnames or []
    require(
        len(set(fields)) == len(fields)
        and set("task_id run_id parent_id include_in_total currency cost".split())
        <= set(fields),
        "Invalid ledger header",
    )
    ledger, by_currency, unknown = {}, {}, 0
    for row in rows:
        require(None not in row and None not in row.values(), "Invalid ledger row")
        key = row["task_id"], row["run_id"]
        require(
            all(value == value.strip() for value in (*key, row["parent_id"])),
            "Ledger IDs must not have surrounding whitespace",
        )
        require(all(key) and key not in ledger, "Missing or duplicate task/run")
        require(row["include_in_total"] in ("YES", "NO"), "Use YES or NO")
        currency, cost = row["currency"], row["cost"]
        require(not currency or re.fullmatch(r"[A-Z]{3}", currency), "Invalid currency")
        require(
            cost in UNPRICED_COSTS
            or (currency and re.fullmatch(r"\d{1,12}(\.\d{1,10})?", cost)),
            "Invalid measured cost or currency",
        )
        ledger[key] = row
    for key, row in ledger.items():
        counted = row["include_in_total"] == "YES"
        parent, seen = row["parent_id"], {key}
        while parent:
            ancestor = key[0], parent
            require(
                ancestor in ledger and ancestor not in seen, "Missing or cyclic parent"
            )
            seen.add(ancestor)
            require(
                not counted or ledger[ancestor]["include_in_total"] == "NO",
                "Overlapping totals",
            )
            parent = ledger[ancestor]["parent_id"]
        if not counted or key[0] != task:
            continue
        currency, cost = row["currency"], row["cost"]
        if cost in UNPRICED_COSTS:
            unknown += 1
            continue
        with localcontext() as context:
            context.prec = 40
            by_currency[currency] = by_currency.get(currency, Decimal(0)) + Decimal(
                cost
            )
    return {
        "task_id": task,
        "known_subtotals": {k: str(v) for k, v in by_currency.items()},
        "unpriced_included_runs": unknown,
        "authority": "NOT_EVALUATED",
    }


def load_version(folder, version, expected):
    require(re.fullmatch(r"\d{8}T\d{12}Z-[a-f0-9]{12}", version), "Invalid version")
    base = folder / "Archive" / version
    raw = read(base / "manifest.json")
    require(digest(raw) == expected, "Manifest digest mismatch")
    manifest = parse(raw)
    require(
        manifest["version"] == version
        and manifest["mode"] in ("checkpoint", "handoff"),
        "Invalid manifest",
    )
    files = {
        name: read(base / name)
        for name in ("ACTIVE_TASK.json", "TASK_STATE.json", "COST_LEDGER.csv")
    }
    require(
        {n: digest(v) for n, v in files.items()} == manifest["files"],
        "Snapshot digest mismatch",
    )
    return files, summary(files)


def current(folder):
    text = read(folder / "CURRENT.md").decode("utf-8")
    match = re.fullmatch(
        r"# VALORA · (checkpoint|handoff)\n\nVersion: ([\w-]+)\nSHA256: ([a-f0-9]{64})\n",
        text,
    )
    require(match, "Malformed pointer")
    files, info = load_version(folder, match[2], match[3])
    require(
        parse(read(folder / "Archive" / match[2] / "manifest.json"))["mode"]
        == match[1],
        "Mode mismatch",
    )
    return files, dict(info, version=match[2], mode=match[1])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=("verify", "resume", "checkpoint", "handoff"))
    p.add_argument("--root", required=True, type=Path)
    p.add_argument(
        "--previous", help="Expected CURRENT version or INIT for a new store"
    )
    p.add_argument(
        "--version",
        help="Read an archived version with independently retained --sha256",
    )
    p.add_argument("--sha256")
    args = p.parse_args()
    require(sys.version_info >= (3, 12), "Python 3.12+ required")
    require(
        args.root.is_absolute()
        and ".." not in args.root.parts
        and not str(args.root).startswith("\\\\"),
        "Expected absolute local root",
    )
    root = safe(args.root)
    folder = safe(root / "Management" / "Handoffs")
    pointer = safe(folder / "CURRENT.md")
    if args.version or args.sha256:
        require(
            args.mode == "verify" and args.version and args.sha256,
            "Use verify with version and sha256",
        )
        _, result = load_version(folder, args.version, args.sha256)
        return dict(result, version=args.version, status="ARCHIVE_ONLY")
    if args.mode in ("verify", "resume"):
        files, result = current(folder)
        try:
            matches = inputs(root) == files
        except (OSError, ValueError, KeyError, TypeError):
            matches = False
        return dict(result, status="LOCAL_MATCH" if matches else "INPUT_DRIFT")
    require(args.previous, "Explicit previous version required")
    require((root / "Management").is_dir(), "Missing Management folder")
    folder.mkdir(exist_ok=True)
    lock = folder / ".writer"
    try:
        with safe(lock).open("xb"):
            pass
    except FileExistsError:
        raise ValueError(
            "Snapshot writer already exists; verify ownership before recovery"
        ) from None
    try:
        archive = safe(folder / "Archive")
        archive.mkdir(exist_ok=True)
        if pointer.exists():
            _, previous = current(folder)
            require(previous["version"] == args.previous, "Stale previous version")
        else:
            require(
                args.previous == "INIT" and not any(archive.iterdir()),
                "Inspect missing pointer",
            )
        files = inputs(root)
        summary(files)
        version = (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ-")
            + uuid.uuid4().hex[:12]
        )
        target = archive / version
        target.mkdir()
        for name, data in files.items():
            write(target / name, data)
        raw = encode(
            {
                "version": version,
                "mode": args.mode,
                "previous": args.previous,
                "files": {n: digest(v) for n, v in files.items()},
            }
        )
        write(target / "manifest.json", raw)
        checksum = digest(raw)
        load_version(folder, version, checksum)
        temp = folder / (version + ".tmp")
        write(
            temp,
            (
                "# VALORA · "
                + args.mode
                + "\n\nVersion: "
                + version
                + "\nSHA256: "
                + checksum
                + "\n"
            ).encode(),
        )
        require(inputs(root) == files, "Inputs changed while saving")
        os.replace(temp, pointer)
        _, result = current(folder)
        return dict(result, status="SAVED", sha256=checksum)
    finally:
        lock.unlink()


if __name__ == "__main__":
    try:
        result = main()
        print(json.dumps(result))
        sys.exit(2 if result["status"] == "INPUT_DRIFT" else 0)
    except (KeyError, TypeError, OSError, ValueError, csv.Error) as exc:
        print(
            json.dumps(
                {
                    "status": "UNVERIFIED",
                    "reason": str(exc)
                    if type(exc) is ValueError
                    else type(exc).__name__,
                }
            ),
            file=sys.stderr,
        )
        sys.exit(1)
