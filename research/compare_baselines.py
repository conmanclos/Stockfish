#!/usr/bin/env python3
"""Compare two Stockfish bench captures under matching build and host conditions."""
from __future__ import annotations

import argparse
import json
import statistics
import subprocess
from pathlib import Path

try:
    from research.capture_baseline import parse_bench_metrics
except ModuleNotFoundError:
    from capture_baseline import parse_bench_metrics


def load_manifest(path: Path) -> dict:
    try:
        return json.loads(path.expanduser().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read manifest {path}: {exc}") from exc


def compiler_fingerprint(manifest: dict) -> dict:
    output = manifest["engine"]["compiler"].get("output", "")
    wanted = (
        "Compiled by",
        "Compilation architecture",
        "Compilation settings",
        "Compiler __VERSION__ macro",
    )
    return {
        line.split(":", 1)[0].strip(): line.split(":", 1)[1].strip()
        for line in output.splitlines()
        if ":" in line and line.split(":", 1)[0].strip() in wanted
    }


def network_fingerprint(manifest: dict) -> dict:
    return {
        name: item.get("sha256")
        for name, item in manifest["engine"].get("supported_networks", {}).items()
    }


def compare(baseline: dict, candidate: dict, noise_threshold_percent: float = 10.0) -> dict:
    base_metrics = baseline["bench"]["metrics"]
    cand_metrics = candidate["bench"]["metrics"]
    base_runs = baseline["bench"].get("runs", [])
    candidate_runs = candidate["bench"].get("runs", [])
    base_node_counts = [item["metrics"].get("nodes") for item in base_runs]
    candidate_node_counts = [item["metrics"].get("nodes") for item in candidate_runs]
    base_nps = base_metrics.get("nodes_per_second")
    cand_nps = cand_metrics.get("nodes_per_second")
    nps_change = (
        ((cand_nps / base_nps) - 1.0) * 100.0
        if base_nps and cand_nps else None
    )
    base_time = base_metrics.get("total_time_ms")
    cand_time = cand_metrics.get("total_time_ms")
    time_change = (
        ((cand_time / base_time) - 1.0) * 100.0
        if base_time and cand_time else None
    )

    base_networks = network_fingerprint(baseline)
    candidate_networks = network_fingerprint(candidate)
    base_compiler = compiler_fingerprint(baseline)
    candidate_compiler = compiler_fingerprint(candidate)
    base_hardware = baseline["host"]["cpu"].get("hardware_summary")
    candidate_hardware = candidate["host"]["cpu"].get("hardware_summary")
    checks = {
        "same_host_system": baseline["host"].get("system") == candidate["host"].get("system"),
        "same_host_release": baseline["host"].get("release") == candidate["host"].get("release"),
        "same_host_architecture": baseline["host"]["cpu"].get("machine")
        == candidate["host"]["cpu"].get("machine"),
        "same_host_logical_cpu_count": baseline["host"]["cpu"].get("logical_cpu_count")
        == candidate["host"]["cpu"].get("logical_cpu_count"),
        "same_hardware_model_when_available": (base_hardware is None and candidate_hardware is None)
        or (base_hardware is not None and base_hardware == candidate_hardware),
        "same_compiler_configuration": bool(base_compiler) and base_compiler == candidate_compiler,
        "same_network_hashes": bool(base_networks)
        and base_networks == candidate_networks
        and all(value is not None for value in base_networks.values()),
        "same_bench_run_count": len(base_runs) == len(candidate_runs),
        "baseline_nodes_consistent": len(set(base_node_counts)) <= 1,
        "candidate_nodes_consistent": len(set(candidate_node_counts)) <= 1,
        "same_bench_node_count": base_metrics.get("nodes") == cand_metrics.get("nodes"),
        "both_compiler_runs_succeeded": baseline["engine"]["compiler"].get("returncode") == 0
        and candidate["engine"]["compiler"].get("returncode") == 0,
        "both_uci_runs_succeeded": baseline["engine"].get("uci_exit_code") == 0
        and candidate["engine"].get("uci_exit_code") == 0,
        "both_bench_runs_succeeded": baseline["bench"].get("returncode") == 0
        and candidate["bench"].get("returncode") == 0,
    }
    comparable = all(checks.values())
    verdict = "not-comparable"
    if comparable and nps_change is not None:
        if nps_change > noise_threshold_percent:
            verdict = "faster"
        elif nps_change < -noise_threshold_percent:
            verdict = "slower"
        else:
            verdict = f"within-{noise_threshold_percent:g}-percent"

    return {
        "comparable": comparable,
        "checks": checks,
        "baseline": {
            "source_commit": baseline["source"].get("commit"),
            "engine_sha256": baseline["engine"].get("sha256"),
            "nodes": base_metrics.get("nodes"),
            "total_time_ms": base_time,
            "nodes_per_second": base_nps,
        },
        "candidate": {
            "source_commit": candidate["source"].get("commit"),
            "engine_sha256": candidate["engine"].get("sha256"),
            "nodes": cand_metrics.get("nodes"),
            "total_time_ms": cand_time,
            "nodes_per_second": cand_nps,
        },
        "change": {
            "nps_percent": nps_change,
            "time_percent": time_change,
            "verdict": verdict,
            "noise_threshold_percent": noise_threshold_percent,
            "interpretation": (
                "Performance fingerprint only. A bench speed change is not an Elo result."
            ),
        },
    }



def run_bench(engine_path: str, timeout: int) -> dict:
    path = Path(engine_path).expanduser().resolve()
    proc = subprocess.run(
        [str(path), "bench"], cwd=str(path.parent),
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, timeout=timeout, check=False,
    )
    return {
        "engine": str(path),
        "returncode": proc.returncode,
        "metrics": parse_bench_metrics(proc.stdout),
    }


def paired_benchmark(baseline_path: str, candidate_path: str,
                     runs: int, timeout: int) -> dict:
    engines = {"baseline": baseline_path, "candidate": candidate_path}
    warmups = {}
    for label in ("baseline", "candidate"):
        warmups[label] = run_bench(engines[label], timeout)

    pairs = []
    for index in range(runs):
        order = ("baseline", "candidate") if index % 2 == 0 else ("candidate", "baseline")
        pair = {"pair": index + 1, "order": list(order)}
        for label in order:
            pair[label] = run_bench(engines[label], timeout)
        base = pair["baseline"]["metrics"]
        cand = pair["candidate"]["metrics"]
        base_nps, cand_nps = base.get("nodes_per_second"), cand.get("nodes_per_second")
        pair["nps_change_percent"] = (
            ((cand_nps / base_nps) - 1.0) * 100.0
            if base_nps and cand_nps else None
        )
        pairs.append(pair)

    all_runs = [*warmups.values()]
    for pair in pairs:
        all_runs.extend([pair["baseline"], pair["candidate"]])
    successful = all(
        item["returncode"] == 0
        and item["metrics"].get("nodes") is not None
        and item["metrics"].get("nodes_per_second") is not None
        for item in all_runs
    )
    node_counts = [item["metrics"].get("nodes") for item in all_runs]
    all_nodes_equal = bool(node_counts) and len(set(node_counts)) == 1
    base_nps = [pair["baseline"]["metrics"]["nodes_per_second"] for pair in pairs
                if pair["baseline"]["metrics"].get("nodes_per_second") is not None]
    cand_nps = [pair["candidate"]["metrics"]["nodes_per_second"] for pair in pairs
                if pair["candidate"]["metrics"].get("nodes_per_second") is not None]
    deltas = [pair["nps_change_percent"] for pair in pairs
              if pair["nps_change_percent"] is not None]
    median_delta = statistics.median(deltas) if deltas else None
    return {
        "runs_per_engine": runs,
        "warmups": warmups,
        "pairs": pairs,
        "baseline_median_nps": int(statistics.median(base_nps)) if base_nps else None,
        "candidate_median_nps": int(statistics.median(cand_nps)) if cand_nps else None,
        "median_paired_nps_change_percent": median_delta,
        "min_paired_nps_change_percent": min(deltas) if deltas else None,
        "max_paired_nps_change_percent": max(deltas) if deltas else None,
        "median_absolute_deviation_percent": statistics.median(abs(value - median_delta) for value in deltas) if deltas and median_delta is not None else None,
        "successful": successful,
        "all_nodes_equal": all_nodes_equal,
        "interpretation": "Alternating paired bench runs reduce order drift; this remains a performance fingerprint, not an Elo result.",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--paired-runs", type=int, default=0,
                        help="Alternating paired bench repetitions per engine")
    parser.add_argument("--bench-timeout", type=int, default=600)
    parser.add_argument("--noise-threshold-percent", type=float, default=10.0,
                        help="NPS differences inside this band are reported as measurement noise")
    parser.add_argument("--require-comparable", action="store_true")
    args = parser.parse_args()

    try:
        baseline = load_manifest(args.baseline)
        candidate = load_manifest(args.candidate)
        if args.noise_threshold_percent <= 0:
            parser.error("noise-threshold-percent must be positive")
        result = compare(baseline, candidate, args.noise_threshold_percent)
        if args.paired_runs:
            if args.paired_runs < 1 or args.bench_timeout < 1:
                parser.error("paired-runs and bench-timeout must be positive")
            paired = paired_benchmark(
                baseline["engine"]["path"], candidate["engine"]["path"],
                args.paired_runs, args.bench_timeout,
            )
            result["paired_benchmark"] = paired
            result["checks"]["paired_bench_runs_succeeded"] = paired["successful"]
            result["checks"]["paired_bench_node_counts_equal"] = paired["all_nodes_equal"]
            result["comparable"] = result["comparable"] and paired["successful"] and paired["all_nodes_equal"]
            paired_change = paired["median_paired_nps_change_percent"]
            if paired_change is not None:
                result["change"]["nps_percent"] = paired_change
                if not result["comparable"]:
                    result["change"]["verdict"] = "not-comparable"
                elif paired_change > args.noise_threshold_percent:
                    result["change"]["verdict"] = "faster"
                elif paired_change < -args.noise_threshold_percent:
                    result["change"]["verdict"] = "slower"
                else:
                    result["change"]["verdict"] = f"within-{args.noise_threshold_percent:g}-percent"
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))

    output = args.output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    if args.require_comparable and not result["comparable"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
