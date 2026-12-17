#!/usr/bin/env python3
"""Re-search the union of independent engines' candidate moves with one judge engine."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import chess

try:
    from research.engine_lab import EngineError, UciProcess, validate_result
except ModuleNotFoundError:
    from engine_lab import EngineError, UciProcess, validate_result


def parse_option(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("judge option must be OPTION=VALUE")
    name, setting = value.split("=", 1)
    if not name.strip():
        raise argparse.ArgumentTypeError("judge option name must be non-empty")
    return name.strip(), setting


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def collect_candidates(analysis: dict, reference_engine: str, top_n: int,
                       board: chess.Board) -> tuple[list[str], set[str], dict[str, list[str]]]:
    union: set[str] = set()
    reference: set[str] = set()
    sources: dict[str, list[str]] = {}
    found_reference = False
    for engine in analysis["engines"]:
        name = engine["name"]
        moves = []
        for line in engine["lines"][:top_n]:
            if not line.get("pv"):
                continue
            move = line["pv"][0]
            try:
                board.parse_uci(move)
            except ValueError as exc:
                raise EngineError(f"{name}: candidate root move {move!r} is illegal") from exc
            moves.append(move)
            union.add(move)
            sources.setdefault(move, []).append(name)
        if name == reference_engine:
            reference = set(moves)
            found_reference = True
    if not found_reference:
        raise EngineError(f"reference engine {reference_engine!r} is missing from the suite report")
    return sorted(union), reference, {
        move: sorted(set(names)) for move, names in sorted(sources.items())
    }


def summarize(results: list[dict]) -> dict:
    analyzed = [item for item in results if "new_candidates" in item]
    if not analyzed:
        return {
            "position_count": len(results),
            "analyzed_position_count": 0,
            "skipped_position_count": len(results),
            "positions_with_new_candidates": 0,
            "judge_selected_new_candidate_count": 0,
            "judge_changed_reference_bestmove_count": 0,
            "mean_candidate_union_size": None,
        }
    with_new = [item for item in analyzed if item["new_candidates"]]
    selected_new = [item for item in analyzed if item["judge_selected_new_candidate"]]
    changed = [item for item in analyzed if item["judge_bestmove"] != item["reference_bestmove"]]
    return {
        "position_count": len(results),
        "analyzed_position_count": len(analyzed),
        "skipped_position_count": len(results) - len(analyzed),
        "positions_with_new_candidates": len(with_new),
        "judge_selected_new_candidate_count": len(selected_new),
        "judge_changed_reference_bestmove_count": len(changed),
        "mean_candidate_union_size": sum(len(item["candidate_union"]) for item in analyzed) / len(analyzed),
        "new_candidate_selection_rate": len(selected_new) / len(with_new) if with_new else 0.0,
    }

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", type=Path, required=True, help="JSON report from run_suite.py")
    parser.add_argument("--judge", type=Path, required=True, help="UCI judge engine executable")
    parser.add_argument("--judge-name", default="stockfish-judge")
    parser.add_argument("--reference-engine", default="stockfish",
                        help="Engine name whose original bestmove is the baseline reference")
    parser.add_argument("--candidate-rank", type=int, default=5,
                        help="Number of root candidates to take from each engine")
    parser.add_argument("--judge-time-ms", type=int, default=1000)
    parser.add_argument("--max-multipv", type=int, default=10)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--hash-mb", type=int, default=256)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--judge-option", action="append", type=parse_option, default=[],
                        metavar="OPTION=VALUE")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    suite_path = args.suite.expanduser().resolve()
    judge_path = args.judge.expanduser().resolve()
    if not suite_path.is_file():
        parser.error(f"suite report does not exist: {suite_path}")
    if not judge_path.is_file():
        parser.error(f"judge executable does not exist: {judge_path}")
    if not judge_path.stat().st_mode & 0o111:
        parser.error(f"judge executable is not executable: {judge_path}")
    if min(args.candidate_rank, args.judge_time_ms, args.max_multipv,
           args.threads, args.hash_mb) < 1 or args.timeout <= 0:
        parser.error("candidate-rank, judge-time-ms, max-multipv, threads, hash-mb, and timeout must be positive")

    try:
        suite = json.loads(suite_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        parser.error(f"invalid suite JSON: {exc}")
    positions = suite.get("positions")
    if not isinstance(positions, list) or not positions:
        parser.error("suite report contains no positions")

    custom_options = {name: value for name, value in args.judge_option}
    results = []
    started = time.monotonic()
    try:
        with UciProcess(args.judge_name, str(judge_path), args.timeout) as judge:
            for index, item in enumerate(positions, 1):
                board = chess.Board(item["fen"])
                analysis = item["analysis"]
                candidates, reference_candidates, sources = collect_candidates(
                    analysis, args.reference_engine, args.candidate_rank, board
                )
                if not candidates:
                    results.append({
                        "id": item.get("id"),
                        "fen": item["fen"],
                        "skipped": "no legal candidates in source analyses",
                        "candidate_union": [],
                        "new_candidates": [],
                    })
                    continue

                reference_result = next(
                    engine for engine in analysis["engines"]
                    if engine["name"] == args.reference_engine
                )
                searchmoves = candidates
                result = judge.analyze(
                    item["fen"], min(args.max_multipv, len(searchmoves)),
                    args.judge_time_ms, args.threads, args.hash_mb,
                    custom_options, searchmoves,
                )
                validate_result(result, board, set(searchmoves))
                new_candidates = sorted(set(candidates) - reference_candidates)
                reference_bestmove = reference_result["bestmove"]
                selected_new = result.bestmove in new_candidates
                results.append({
                    "id": item.get("id"),
                    "fen": item["fen"],
                    "candidate_union": candidates,
                    "candidate_sources": sources,
                    "reference_candidates": sorted(reference_candidates),
                    "new_candidates": new_candidates,
                    "reference_bestmove": reference_bestmove,
                    "judge_bestmove": result.bestmove,
                    "judge_selected_new_candidate": selected_new,
                    "judge_result": asdict(result),
                })
                print(f"[{index}/{len(positions)}] {item.get('id', index)}: "
                      f"{len(candidates)} candidates, {len(new_candidates)} new, "
                      f"judge={result.bestmove}", flush=True)
    except (EngineError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    report = {
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_suite": {"path": str(suite_path), "sha256": sha256_file(suite_path)},
        "judge": {
            "name": args.judge_name,
            "path": str(judge_path),
            "sha256": sha256_file(judge_path),
            "uci_options": sorted(judge.available_options.values()),
            "configured_options": dict(judge.configured_options),
        },
        "settings": {
            "reference_engine": args.reference_engine,
            "candidate_rank_per_engine": args.candidate_rank,
            "judge_time_ms_per_position": args.judge_time_ms,
            "max_multipv": args.max_multipv,
            "threads": args.threads,
            "hash_mb": args.hash_mb,
            "judge_options": custom_options,
        },
        "elapsed_ms": round((time.monotonic() - started) * 1000),
        "summary": summarize(results),
        "positions": results,
        "interpretation": (
            "Candidate-union re-search diagnostic only. It does not prove an Elo gain; "
            "compare complete move-selection policies in paired Fastchess games."
        ),
    }
    output = args.output.expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Candidate verification report: {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
