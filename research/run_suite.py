#!/usr/bin/env python3
"""Run the UCI research harness over every position in an EPD suite."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import chess


def parse_engine_spec(value: str) -> tuple[str, Path]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("engine must be NAME=/path/to/uci-engine")
    name, raw_path = value.split("=", 1)
    if not name.strip() or not raw_path.strip():
        raise argparse.ArgumentTypeError("engine name and path must be non-empty")
    return name.strip(), Path(raw_path).expanduser().resolve()


def parse_engine_option(value: str) -> tuple[str, str, str]:
    if ":" not in value or "=" not in value:
        raise argparse.ArgumentTypeError("engine option must be ENGINE:OPTION=VALUE")
    engine, setting = value.split(":", 1)
    option, setting_value = setting.split("=", 1)
    if not engine.strip() or not option.strip():
        raise argparse.ArgumentTypeError("engine and option names must be non-empty")
    return engine.strip(), option.strip(), setting_value

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_epd_positions(path: Path) -> list[dict]:
    positions = []
    for line_number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        board = chess.Board()
        try:
            operations = board.set_epd(line)
        except ValueError as exc:
            raise ValueError(f"{path}:{line_number}: invalid EPD: {exc}") from exc
        if not board.is_valid():
            raise ValueError(f"{path}:{line_number}: EPD describes an invalid position")
        positions.append({
            "id": operations.get("id", f"position-{line_number}"),
            "fen": board.fen(),
        })
    if not positions:
        raise ValueError(f"{path}: no EPD positions found")
    return positions


def summarize_positions(positions: list[dict], engine_count: int) -> dict:
    if engine_count < 2:
        agreement_rate = None
    else:
        decisions = [
            item["analysis"]["candidate_diversity"]["all_bestmoves_agree"]
            for item in positions
        ]
        agreement_rate = sum(decisions) / len(decisions)
    jaccard_values = [
        pair["jaccard_overlap"]
        for item in positions
        for pair in item["analysis"]["candidate_diversity"]["pairwise"]
        if pair["jaccard_overlap"] is not None
    ]
    union_sizes = [
        item["analysis"]["candidate_diversity"]["candidate_union_size"]
        for item in positions
    ]
    return {
        "position_count": len(positions),
        "engine_count": engine_count,
        "bestmove_agreement_rate": agreement_rate,
        "mean_candidate_union_size": sum(union_sizes) / len(union_sizes),
        "mean_pairwise_jaccard_overlap": (
            sum(jaccard_values) / len(jaccard_values) if jaccard_values else None
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--epd", type=Path, required=True, help="EPD suite")
    parser.add_argument("--engine", action="append", type=parse_engine_spec, required=True,
                        metavar="NAME=PATH", help="Repeat for each independent UCI engine")
    parser.add_argument("--engine-option", action="append", type=parse_engine_option, default=[],
                        metavar="ENGINE:OPTION=VALUE", help="Set an advertised UCI option for one engine")
    parser.add_argument("--multipv", type=int, default=5)
    parser.add_argument("--total-budget-ms", type=int, default=3000,
                        help="Total requested movetime per position, split across engines")
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--hash-mb", type=int, default=256)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    if args.multipv < 1 or args.total_budget_ms < len(args.engine):
        parser.error("multipv must be positive and total-budget-ms must cover every engine")
    if args.threads < 1 or args.hash_mb < 1 or args.timeout <= 0:
        parser.error("threads, hash-mb, and timeout must be positive")
    names = [name for name, _ in args.engine]
    if len(names) != len(set(names)):
        parser.error("engine names must be unique")
    unknown_option_engines = sorted({name for name, _, _ in args.engine_option} - set(names))
    if unknown_option_engines:
        parser.error("engine options refer to unknown engines: " + ", ".join(unknown_option_engines))
    for name, executable in args.engine:
        if not executable.is_file():
            parser.error(f"engine executable does not exist: {executable}")
        if not os.access(executable, os.X_OK):
            parser.error(f"engine executable is not executable: {executable}")

    epd_path = args.epd.expanduser().resolve()
    if not epd_path.is_file():
        parser.error(f"EPD suite does not exist: {epd_path}")
    try:
        positions = load_epd_positions(epd_path)
    except ValueError as exc:
        parser.error(str(exc))

    engine_lab = Path(__file__).with_name("engine_lab.py").resolve()
    per_position_budget = args.total_budget_ms
    started = time.monotonic()
    reports = []
    for index, position in enumerate(positions, 1):
        command = [
            sys.executable, str(engine_lab),
            "--fen", position["fen"],
            "--multipv", str(args.multipv),
            "--total-budget-ms", str(per_position_budget),
            "--threads", str(args.threads),
            "--hash-mb", str(args.hash_mb),
            "--timeout", str(args.timeout),
            "--json",
        ]
        for name, executable in args.engine:
            command.extend(["--engine", f"{name}={executable}"])
        for name, option_name, option_value in args.engine_option:
            command.extend(["--engine-option", f"{name}:{option_name}={option_value}"])
        try:
            result = subprocess.run(
                command, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=max(args.timeout * len(args.engine) + 30, 60), check=False,
            )
        except subprocess.TimeoutExpired:
            print(f"ERROR: timed out at suite position {index} ({position['id']})", file=sys.stderr)
            return 2
        if result.returncode != 0:
            print(f"ERROR at suite position {index} ({position['id']}):", file=sys.stderr)
            print(result.stderr or result.stdout, file=sys.stderr)
            return 2
        try:
            analysis = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            print(f"ERROR: harness returned invalid JSON at position {index}: {exc}", file=sys.stderr)
            return 2
        reports.append({
            "id": position["id"],
            "fen": position["fen"],
            "analysis": analysis,
        })
        print(f"[{index}/{len(positions)}] {position['id']}: "
              f"{len(analysis['candidate_diversity']['per_engine_candidates'])} engines, "
              f"{analysis['candidate_diversity']['candidate_union_size']} distinct candidates",
              flush=True)

    manifest = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "epd": {"path": str(epd_path), "sha256": sha256_file(epd_path)},
        "engines": [
            {"name": name, "path": str(path), "sha256": sha256_file(path)}
            for name, path in args.engine
        ],
        "budget": {
            "requested_movetime_ms_per_position": per_position_budget,
            "allocated_movetime_ms_per_engine": per_position_budget // len(args.engine),
            "threads_per_engine": args.threads,
            "hash_mb_per_engine": args.hash_mb,
            "multipv": args.multipv,
            "engine_options": [list(item) for item in args.engine_option],
            "position_count": len(positions),
        },
        "elapsed_ms": round((time.monotonic() - started) * 1000),
        "summary": summarize_positions(reports, len(args.engine)),
        "positions": reports,
    }
    output = args.output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Suite report: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
