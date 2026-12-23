"""Record runner speed and fixture wall time for the FULL comparison."""

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import time


SAMPLES = 5
ITERATIONS = 10_000_000


def fixed_cpu_work():
    value = 1
    for number in range(ITERATIONS):
        value = (value * 1_664_525 + number + 1_013_904_223) & 0xFFFFFFFF
    return value


def read_optional(path):
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return None


def runner_configuration():
    cgroup = read_optional(Path("/proc/self/cgroup")) or ""
    cpu_group = next((line[3:] for line in cgroup.splitlines() if line.startswith("0::")), "/")
    group_path = Path("/sys/fs/cgroup") / cpu_group.lstrip("/")
    cpu_info = read_optional(Path("/proc/cpuinfo")) or ""
    cpu_model = next((line.split(":", 1)[1].strip() for line in cpu_info.splitlines()
                      if line.startswith("model name") and ":" in line), None)
    affinity = getattr(os, "sched_getaffinity", None)
    return {
        "image_os": os.environ.get("ImageOS"),
        "image_version": os.environ.get("ImageVersion"),
        "runner_os": os.environ.get("RUNNER_OS"),
        "runner_arch": os.environ.get("RUNNER_ARCH"),
        "os": platform.platform(),
        "cpu_model": cpu_model or os.environ.get("PROCESSOR_IDENTIFIER") or platform.processor(),
        "logical_cpus": os.cpu_count(),
        "affinity_cpus": len(affinity(0)) if affinity else None,
        "cpu_max": read_optional(group_path / "cpu.max"),
        "memory_max": read_optional(group_path / "memory.max"),
        "python": platform.python_version(),
    }


def measure_cpu():
    checksum = fixed_cpu_work()
    samples = []
    for _ in range(SAMPLES):
        wall_start = time.perf_counter()
        cpu_start = time.process_time()
        result = fixed_cpu_work()
        samples.append({
            "wall_seconds": time.perf_counter() - wall_start,
            "cpu_seconds": time.process_time() - cpu_start,
        })
        if result != checksum:
            raise RuntimeError("CPU probe work differed across samples")
    median = statistics.median(sample["wall_seconds"] for sample in samples)
    spread = max(abs(sample["wall_seconds"] / median - 1) for sample in samples)
    return {"iterations": ITERATIONS, "checksum": checksum, "samples": samples,
            "median_wall_seconds": median, "max_relative_deviation": spread,
            "runner": runner_configuration()}


def write_json(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")


def run_fixture(mode):
    destination = Path(os.environ["RUNNER_TEMP"]) / "valora-full-bench" / mode
    destination.mkdir(parents=True)
    write_json(destination / "runner.json", measure_cpu() | {
        "versions": sorted((dist.metadata["Name"], dist.version)
                           for dist in importlib.metadata.distributions()),
    })
    env = os.environ | {"VALORA_BENCH_TIMING_DIR": str(destination)}
    fixture = Path(__file__).with_name("sec001_pg_fixture.py")
    start = time.perf_counter()
    result = subprocess.run([sys.executable, str(fixture), mode], env=env, check=False)
    write_json(destination / "fixture.json", {
        "mode": mode, "elapsed_seconds": time.perf_counter() - start, "exit_code": result.returncode,
    })
    return result.returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("probe", "regression", "security", "security-lane"))
    args = parser.parse_args()
    if args.mode == "probe":
        print(json.dumps(measure_cpu()))
    else:
        raise SystemExit(run_fixture(args.mode))
