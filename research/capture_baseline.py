#!/usr/bin/env python3
"""Capture a reproducible Stockfish build and bench baseline.

The built-in bench is a performance fingerprint, not a playing-strength test.
Use paired self-play to measure Elo.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path


def run(command: list[str], timeout: int, input_text: str | None = None) -> dict:
    try:
        result = subprocess.run(
            command, input=input_text, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=timeout, check=False,
        )
        return {"returncode": result.returncode, "output": result.stdout}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"returncode": None, "output": "", "error": str(exc)}


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_value(root: Path, *args: str) -> str | None:
    result = run(["git", "-C", str(root), *args], timeout=10)
    if result["returncode"] == 0:
        return result["output"].strip()
    return None


def parse_uci_identity(output: str) -> tuple[dict, dict]:
    identity: dict[str, str] = {}
    networks: dict[str, str] = {}
    for line in output.splitlines():
        if line.startswith("id name "):
            identity["name"] = line[8:]
        elif line.startswith("id author "):
            identity["author"] = line[10:]
        elif line.startswith("option name ") and " type string default " in line:
            name, default = line[len("option name "):].split(" type string default ", 1)
            if name in ("EvalFile", "EvalFileSmall") and default:
                networks[name] = default
    return identity, networks


def parse_bench_metrics(output: str) -> dict:
    patterns = {
        "total_time_ms": r"Total time \(ms\)\s*:\s*(\d+)",
        "nodes": r"Nodes searched\s*:\s*(\d+)",
        "nodes_per_second": r"Nodes/second\s*:\s*(\d+)",
    }
    metrics = {}
    for key, pattern in patterns.items():
        match = re.search(pattern, output, re.IGNORECASE)
        metrics[key] = int(match.group(1)) if match else None
    return metrics



def parse_macos_hardware_summary(output: str) -> dict[str, str]:
    """Keep useful hardware characteristics while excluding serials and UUIDs."""
    allowed = {"Model Name", "Model Identifier", "Chip", "Total Number of Cores", "Memory"}
    summary = {}
    for line in output.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        if key in allowed:
            summary[key] = value.strip()
    return summary

def network_manifest(engine_dir: Path, root: Path, names: dict[str, str]) -> dict:
    output = {}
    for option, filename in names.items():
        candidates = [engine_dir / filename, root / filename, Path.cwd() / filename]
        found = next((path.resolve() for path in candidates if path.is_file()), None)
        output[option] = {
            "filename": filename,
            "path": str(found) if found else None,
            "sha256": sha256_file(found) if found else None,
        }
    return output


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, default=Path("src/stockfish"))
    parser.add_argument("--source-root", type=Path,
                        help="Git worktree used for source metadata and network lookup")
    parser.add_argument("--bench-runs", type=int, default=1,
                        help="Repeated bench runs; the manifest records median metrics")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--timeout-seconds", type=int, default=900)
    args = parser.parse_args()

    engine = args.engine.expanduser().resolve()
    if not engine.is_file():
        parser.error(f"engine binary does not exist: {engine}")
    if not os.access(engine, os.X_OK):
        parser.error(f"engine binary is not executable: {engine}")
    if args.timeout_seconds < 1 or args.bench_runs < 1:
        parser.error("timeout-seconds and bench-runs must be positive")

    root = args.source_root.expanduser().resolve() if args.source_root else Path(__file__).resolve().parents[1]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_dir = (args.output_dir or (root / "research" / "results" / f"baseline-{stamp}")).expanduser()
    source_manifest = {
        "repository_root": str(root),
        "commit": git_value(root, "rev-parse", "HEAD"),
        "branch": git_value(root, "branch", "--show-current"),
        "working_tree_status": git_value(root, "status", "--short"),
    }
    output_dir.mkdir(parents=True, exist_ok=True)

    compiler = run([str(engine), "compiler"], timeout=30)
    uci = run([str(engine)], timeout=30, input_text="uci\nquit\n")
    identity, network_names = parse_uci_identity(uci["output"])
    bench_runs = []
    for run_index in range(1, args.bench_runs + 1):
        bench_run = run([str(engine), "bench"], timeout=args.timeout_seconds)
        bench_runs.append({
            "run": run_index,
            "returncode": bench_run["returncode"],
            "error": bench_run.get("error"),
            "metrics": parse_bench_metrics(bench_run["output"]),
            "output": bench_run["output"],
        })
    metric_keys = ("nodes", "total_time_ms", "nodes_per_second")
    median_metrics = {}
    for key in metric_keys:
        values = [item["metrics"][key] for item in bench_runs if item["metrics"][key] is not None]
        median_metrics[key] = int(statistics.median(values)) if values else None
    bench_output = "\n\n".join("===== BENCH RUN " + str(item["run"]) + " =====\n" + item["output"] for item in bench_runs)
    bench = {
        "returncode": 0 if all(item["returncode"] == 0 for item in bench_runs) else 1,
        "error": next((item["error"] for item in bench_runs if item["error"]), None),
        "metrics": median_metrics,
        "runs": [{key: value for key, value in item.items() if key != "output"} for item in bench_runs],
        "timeout_seconds": args.timeout_seconds,
        "output_file": "bench.txt",
    }

    (output_dir / "compiler.txt").write_text(compiler["output"], encoding="utf-8")
    (output_dir / "uci.txt").write_text(uci["output"], encoding="utf-8")
    (output_dir / "bench.txt").write_text(bench_output, encoding="utf-8")
    cpu = {
        "machine": platform.machine(),
        "processor": platform.processor(),
        "logical_cpu_count": os.cpu_count(),
    }
    if sys.platform == "darwin":
        hardware = run(["system_profiler", "SPHardwareDataType"], timeout=30)
        cpu["hardware_summary"] = parse_macos_hardware_summary(hardware["output"])

    manifest = {
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": "reproducible performance baseline; bench is not an Elo test",
        "engine": {
            "path": str(engine),
            "sha256": sha256_file(engine),
            "uci_identity": identity,
            "compiler": compiler,
            "uci_exit_code": uci["returncode"],
            "supported_networks": network_manifest(engine.parent, root, network_names),
        },
        "source": source_manifest,
        "host": {
            "os": platform.platform(),
            "system": platform.system(),
            "release": platform.release(),
            "cpu": cpu,
            "python": sys.version,
        },
        "bench": {
            "returncode": bench["returncode"],
            "error": bench.get("error"),
            "metrics": bench["metrics"],
            "runs": bench["runs"],
            "timeout_seconds": args.timeout_seconds,
            "output_file": "bench.txt",
        },
        "artifacts": ["compiler.txt", "uci.txt", "bench.txt"],
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Baseline artifacts: {output_dir}")
    print(f"Manifest: {manifest_path}")
    print(f"Engine SHA-256: {manifest['engine']['sha256']}")
    print(f"Bench metrics: {json.dumps(manifest['bench']['metrics'], sort_keys=True)}")
    if compiler["returncode"] != 0 or uci["returncode"] != 0 or bench["returncode"] != 0:
        print("WARNING: one or more capture commands failed; inspect the manifest and text artifacts.")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
