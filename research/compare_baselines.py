#!/usr/bin/env python3
"""Compare two Stockfish bench captures under matching build and host conditions."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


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


def compare(baseline: dict, candidate: dict) -> dict:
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
        "same_compiler_configuration": compiler_fingerprint(baseline)
        == compiler_fingerprint(candidate),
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
        if nps_change > 1.0:
            verdict = "faster"
        elif nps_change < -1.0:
            verdict = "slower"
        else:
            verdict = "within-1-percent"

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
            "interpretation": (
                "Performance fingerprint only. A bench speed change is not an Elo result."
            ),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-comparable", action="store_true")
    args = parser.parse_args()

    try:
        result = compare(load_manifest(args.baseline), load_manifest(args.candidate))
    except (ValueError, KeyError, TypeError) as exc:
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
