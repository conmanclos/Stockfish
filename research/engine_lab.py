#!/usr/bin/env python3
"""Reproducible, rank-only multi-engine analysis harness.

This tool collects independent UCI analyses. It deliberately does not average
centipawn scores across engines: those scales are not guaranteed to be
comparable. Its portfolio ranking is Borda-style and is a research signal,
not a claim that the selected move is objectively best.
"""
from __future__ import annotations

import argparse
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

try:
    import chess
except ImportError:
    raise SystemExit("Missing dependency: install with 'python3 -m pip install -r requirements-research.txt'")

INFO_SCORE = re.compile(r"\bscore\s+(cp|mate)\s+(-?\d+)")
INFO_DEPTH = re.compile(r"\bdepth\s+(\d+)")
INFO_MULTIPV = re.compile(r"\bmultipv\s+(\d+)")
INFO_PV = re.compile(r"\bpv\s+(.+)$")
INFO_NODES = re.compile(r"\bnodes\s+(\d+)")
INFO_NPS = re.compile(r"\bnps\s+(\d+)")
INFO_WDL = re.compile(r"\bwdl\s+(\d+)\s+(\d+)\s+(\d+)")


class EngineError(RuntimeError):
    pass


@dataclass
class EngineResult:
    name: str
    path: str
    elapsed_ms: int
    bestmove: str
    ponder: str | None
    lines: list[dict]
    uci_id_name: str | None = None
    uci_id_author: str | None = None
    uci_options: list[str] = field(default_factory=list)
    configured_options: dict[str, str] = field(default_factory=dict)


class UciProcess:
    def __init__(self, name: str, executable: str, timeout: float):
        self.name = name
        self.executable = executable
        self.timeout = timeout
        self.proc: subprocess.Popen[str] | None = None
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.reader: threading.Thread | None = None
        self.identity: dict[str, str] = {}
        self.available_options: dict[str, str] = {}
        self.configured_options: dict[str, str] = {}
        self.send_lock = threading.Lock()
        self.search_lock = threading.Lock()

    def __enter__(self) -> "UciProcess":
        self.proc = subprocess.Popen(
            [self.executable], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        try:
            self.send("uci")
            handshake = self.until(lambda line: line == "uciok")
            for line in handshake:
                if line.startswith("id name "):
                    self.identity["name"] = line[8:]
                elif line.startswith("id author "):
                    self.identity["author"] = line[10:]
                elif line.startswith("option name ") and " type " in line:
                    option_name = line[len("option name "):].split(" type ", 1)[0]
                    self.available_options[option_name.lower()] = option_name
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def _read(self) -> None:
        assert self.proc and self.proc.stdout
        try:
            for line in self.proc.stdout:
                self.lines.put(line.strip())
        finally:
            self.lines.put(None)

    def send(self, command: str) -> None:
        if not self.proc or self.proc.poll() is not None or not self.proc.stdin:
            raise EngineError(f"{self.name}: engine process is not running")
        with self.send_lock:
            self.proc.stdin.write(command + "\n")
            self.proc.stdin.flush()

    def until(self, predicate, timeout: float | None = None) -> list[str]:
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        seen: list[str] = []
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise EngineError(f"{self.name}: timed out waiting for UCI response")
            try:
                line = self.lines.get(timeout=remaining)
            except queue.Empty:
                raise EngineError(f"{self.name}: timed out waiting for UCI response")
            if line is None:
                code = self.proc.poll() if self.proc else None
                raise EngineError(f"{self.name}: engine exited unexpectedly (code {code})")
            seen.append(line)
            if predicate(line):
                return seen

    def set_option(self, name: str, value: str | int | bool) -> bool:
        actual_name = self.available_options.get(name.lower())
        if actual_name is None:
            return False
        rendered = str(value).lower() if isinstance(value, bool) else str(value)
        if self.configured_options.get(actual_name) == rendered:
            return True
        self.send(f"setoption name {actual_name} value {rendered}")
        self.configured_options[actual_name] = rendered
        return True

    def stop(self) -> None:
        with self.search_lock:
            self.send("stop")

    def ready(self) -> None:
        self.send("isready")
        self.until(lambda line: line == "readyok")

    def analyze(self, fen: str, multipv: int, movetime_ms: int,
                threads: int, hash_mb: int, custom_options: dict[str, str] | None = None,
                searchmoves: list[str] | None = None, new_game: bool = True,
                stop_event: threading.Event | None = None) -> EngineResult:
        if searchmoves:
            board = chess.Board(fen)
            for token in searchmoves:
                try:
                    board.parse_uci(token)
                except ValueError as exc:
                    raise EngineError(f"{self.name}: invalid searchmove {token!r}") from exc
            if len(set(searchmoves)) != len(searchmoves):
                raise EngineError(f"{self.name}: duplicate searchmoves are not allowed")
        self.set_option("Threads", threads)
        self.set_option("Hash", hash_mb)
        self.set_option("MultiPV", min(multipv, len(searchmoves)) if searchmoves else multipv)
        self.set_option("UCI_ShowWDL", True)
        for option_name, option_value in (custom_options or {}).items():
            if not self.set_option(option_name, option_value):
                raise EngineError(f"{self.name}: requested UCI option {option_name!r} is not advertised")
        if new_game:
            self.send("ucinewgame")
        self.send("isready")
        self.until(lambda line: line == "readyok")
        self.send(f"position fen {fen}")
        started = time.monotonic()
        go_command = (f"go movetime {movetime_ms} searchmoves " + " ".join(searchmoves)) if searchmoves else f"go movetime {movetime_ms}"
        with self.search_lock:
            if stop_event is not None and stop_event.is_set():
                raise EngineError(f"{self.name}: search cancelled before start")
            self.send(go_command)
        output = self.until(lambda line: line.startswith("bestmove "))
        elapsed = round((time.monotonic() - started) * 1000)
        best = next(line for line in reversed(output) if line.startswith("bestmove "))
        tokens = best.split()
        bestmove = tokens[1] if len(tokens) > 1 else ""
        ponder = tokens[tokens.index("ponder") + 1] if "ponder" in tokens else None

        parsed_lines = parse_info_lines(output)

        if not bestmove:
            raise EngineError(f"{self.name}: returned an empty bestmove")
        return EngineResult(self.name, self.executable, elapsed, bestmove, ponder,
                            parsed_lines, self.identity.get("name"),
                            self.identity.get("author"),
                            sorted(self.available_options.values()),
                            dict(self.configured_options))

    def __exit__(self, exc_type, exc, tb) -> None:
        if not self.proc or self.proc.poll() is not None:
            return
        try:
            if self.proc.stdin:
                self.send("quit")
            self.proc.wait(timeout=2)
        except (EngineError, OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()


def parse_info_lines(output: Iterable[str]) -> list[dict]:
    """Keep the deepest complete MultiPV record for each rank."""
    latest: dict[int, dict] = {}
    for line in output:
        if not line.startswith("info "):
            continue
        depth_match = INFO_DEPTH.search(line)
        mpv_match = INFO_MULTIPV.search(line)
        score_match = INFO_SCORE.search(line)
        pv_match = INFO_PV.search(line)
        if not (depth_match and score_match and pv_match):
            continue
        rank = int(mpv_match.group(1)) if mpv_match else 1
        depth = int(depth_match.group(1))
        if rank in latest and depth < latest[rank]["depth"]:
            continue
        kind, raw_score = score_match.groups()
        nodes_match = INFO_NODES.search(line)
        nps_match = INFO_NPS.search(line)
        wdl_match = INFO_WDL.search(line)
        latest[rank] = {
            "rank": rank, "depth": depth,
            "score_type": kind, "score": int(raw_score),
            "nodes": int(nodes_match.group(1)) if nodes_match else None,
            "nps": int(nps_match.group(1)) if nps_match else None,
            "wdl": [int(value) for value in wdl_match.groups()] if wdl_match else None,
            "pv": pv_match.group(1).split(),
        }
    return [latest[key] for key in sorted(latest)]

def validate_result(result: EngineResult, board: "chess.Board",
                    allowed_root_moves: set[str] | None = None) -> None:
    if not any(board.legal_moves) and result.bestmove in ("(none)", "0000"):
        return
    if any(board.legal_moves) and not result.lines:
        raise EngineError(f"{result.name}: returned no usable principal variation")
    try:
        move = chess.Move.from_uci(result.bestmove)
    except ValueError as exc:
        raise EngineError(f"{result.name}: invalid UCI bestmove {result.bestmove!r}") from exc
    if move not in board.legal_moves:
        raise EngineError(f"{result.name}: illegal bestmove {result.bestmove} for supplied FEN")
    if allowed_root_moves is not None and result.bestmove not in allowed_root_moves:
        raise EngineError(f"{result.name}: bestmove {result.bestmove} is outside requested searchmoves")
    for line in result.lines:
        if not line["pv"]:
            raise EngineError(f"{result.name}: empty PV at rank {line['rank']}")
        root_move = line["pv"][0]
        if allowed_root_moves is not None and root_move not in allowed_root_moves:
            raise EngineError(f"{result.name}: PV root move {root_move} is outside requested searchmoves")
        replay = board.copy()
        for token in line["pv"]:
            try:
                candidate = replay.parse_uci(token)
            except ValueError as exc:
                raise EngineError(f"{result.name}: illegal PV move {token!r} at rank {line['rank']}") from exc
            replay.push(candidate)


def diversity_summary(results: Iterable[EngineResult]) -> dict:
    """Quantify candidate overlap without treating diversity as playing strength."""
    engines = list(results)
    candidates = {
        result.name: [line["pv"][0] for line in result.lines if line.get("pv")]
        for result in engines
    }
    support: dict[str, list[str]] = {}
    for name, moves in candidates.items():
        for move in set(moves):
            support.setdefault(move, []).append(name)
    pairwise = []
    for index, left in enumerate(engines):
        for right in engines[index + 1:]:
            left_set, right_set = set(candidates[left.name]), set(candidates[right.name])
            union = left_set | right_set
            pairwise.append({
                "engine_a": left.name, "engine_b": right.name,
                "candidate_count_a": len(left_set), "candidate_count_b": len(right_set),
                "shared_candidates": len(left_set & right_set),
                "jaccard_overlap": len(left_set & right_set) / len(union) if union else None,
                "bestmove_agreement": left.bestmove == right.bestmove,
            })
    bestmoves = {result.bestmove for result in engines}
    return {
        "engine_count": len(engines),
        "candidate_union_size": len(support),
        "candidate_support": {move: sorted(names) for move, names in sorted(support.items())},
        "per_engine_candidates": candidates,
        "pairwise": pairwise,
        "all_bestmoves_agree": len(bestmoves) == 1 if len(engines) > 1 else None,
    }

def aggregate(results: Iterable[EngineResult]) -> list[dict]:
    """Aggregate ordinal preferences only; never mix engine score units."""
    scores: dict[str, int] = {}
    appearances: dict[str, int] = {}
    firsts: dict[str, int] = {}
    support: dict[str, list[str]] = {}
    for result in results:
        for line in result.lines:
            move = line["pv"][0]
            rank = line["rank"]
            scores[move] = scores.get(move, 0) + max(0, 100 - 10 * (rank - 1))
            appearances[move] = appearances.get(move, 0) + 1
            support.setdefault(move, []).append(result.name)
            if rank == 1:
                firsts[move] = firsts.get(move, 0) + 1
    return [
        {"move": move, "rank_points": points,
         "first_place_votes": firsts.get(move, 0),
         "engine_support": appearances[move],
         "engines": sorted(support[move])}
        for move, points in sorted(scores.items(),
                                   key=lambda item: (-item[1], -firsts.get(item[0], 0), item[0]))
    ]


def parse_engine_option(spec: str) -> tuple[str, str, str]:
    if ":" not in spec or "=" not in spec:
        raise argparse.ArgumentTypeError("engine option must be ENGINE:OPTION=VALUE")
    engine_name, setting = spec.split(":", 1)
    option_name, value = setting.split("=", 1)
    if not engine_name.strip() or not option_name.strip():
        raise argparse.ArgumentTypeError("engine and option names must be non-empty")
    return engine_name.strip(), option_name.strip(), value

def parse_engine(spec: str) -> tuple[str, str]:
    if "=" not in spec:
        raise argparse.ArgumentTypeError("engine must be NAME=/path/to/uci-engine")
    name, path = spec.split("=", 1)
    if not name.strip() or not path.strip():
        raise argparse.ArgumentTypeError("engine name and executable path must be non-empty")
    return name.strip(), path.strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fen", required=True, help="Position in FEN notation")
    parser.add_argument("--engine", action="append", type=parse_engine, required=True,
                        metavar="NAME=PATH", help="Repeat for each independent UCI engine")
    parser.add_argument("--engine-option", action="append", type=parse_engine_option, default=[],
                        metavar="ENGINE:OPTION=VALUE", help="Set an advertised UCI option for one engine")
    parser.add_argument("--multipv", type=int, default=5)
    parser.add_argument("--total-budget-ms", type=int, default=1500,
                        help="Total engine search time, split evenly across configured engines")
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--hash-mb", type=int, default=256)
    parser.add_argument("--timeout", type=float, default=30.0,
                        help="Maximum UCI response wait in seconds")
    parser.add_argument("--output", type=Path,
                        help="Write the complete JSON report to this path")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    args = parser.parse_args()

    if (args.multipv < 1 or args.total_budget_ms < 1 or args.threads < 1
            or args.hash_mb < 1 or args.timeout <= 0):
        parser.error("multipv, total-budget-ms, threads, hash-mb, and timeout must be positive")
    names = [name for name, _ in args.engine]
    if len(names) != len(set(names)):
        parser.error("engine names must be unique")
    unknown_option_engines = sorted({name for name, _, _ in args.engine_option} - set(names))
    if unknown_option_engines:
        parser.error("engine options refer to unknown engines: " + ", ".join(unknown_option_engines))
    options_by_engine: dict[str, dict[str, str]] = {}
    for name, option_name, option_value in args.engine_option:
        options_by_engine.setdefault(name, {})[option_name] = option_value
    if args.total_budget_ms < len(args.engine):
        parser.error("total-budget-ms must be at least the number of configured engines")
    per_engine_ms = args.total_budget_ms // len(args.engine)
    try:
        board = chess.Board(args.fen)
    except ValueError as exc:
        parser.error(f"invalid FEN: {exc}")
    if not board.is_valid():
        parser.error("FEN describes an invalid chess position")

    results: list[EngineResult] = []
    for name, executable in args.engine:
        resolved = str(Path(executable).expanduser())
        if not Path(resolved).is_file():
            parser.error(f"engine executable does not exist: {resolved}")
        if not os.access(resolved, os.X_OK):
            parser.error(f"engine is not executable: {resolved}")
        try:
            with UciProcess(name, resolved, args.timeout) as engine:
                result = engine.analyze(args.fen, args.multipv, per_engine_ms,
                                        args.threads, args.hash_mb, options_by_engine.get(name, {}))
            validate_result(result, board)
            results.append(result)
        except (EngineError, OSError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

    report = {
        "fen": args.fen,
        "budget": {"total_search_ms": args.total_budget_ms,
                   "allocated_search_ms_per_engine": per_engine_ms,
                   "engine_count": len(args.engine),
                   "threads_per_engine": args.threads, "hash_mb_per_engine": args.hash_mb,
                   "multipv": args.multipv},
        "aggregation": "ordinal_rank_points_only; engine centipawn/mate scores are preserved, never averaged",
        "portfolio_ranking": aggregate(results),
        "candidate_diversity": diversity_summary(results),
        "engines": [asdict(result) for result in results],
    }
    encoded_report = json.dumps(report, indent=2)
    if args.output:
        try:
            args.output.expanduser().write_text(encoded_report + "\n", encoding="utf-8")
        except OSError as exc:
            print(f"ERROR: could not write report: {exc}", file=sys.stderr)
            return 2
    if args.json:
        print(encoded_report)
    else:
        print(f"Position: {args.fen}")
        print("Portfolio candidates (rank points are not centipawns):")
        for index, candidate in enumerate(report["portfolio_ranking"], 1):
            print(f"  {index}. {candidate['move']:<6} points={candidate['rank_points']:<4} "
                  f"firsts={candidate['first_place_votes']} support={candidate['engine_support']}")
        for result in results:
            print(f"\n{result.name}: bestmove {result.bestmove} ({result.elapsed_ms} ms)")
            for line in result.lines:
                score = f"{line['score_type']} {line['score']}"
                print(f"  #{line['rank']} depth={line['depth']} score={score} pv={' '.join(line['pv'])}")
        print("\nResearch note: this ranking is a candidate-prioritization signal, not a verified best-move claim.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
