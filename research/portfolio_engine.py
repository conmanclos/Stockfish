#!/usr/bin/env python3
"""UCI portfolio prototype: parallel Stockfish/Lc0 candidates, Stockfish final judge."""
from __future__ import annotations

import argparse
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    import chess
except ImportError:
    raise SystemExit("Missing dependency: install with 'python3 -m pip install -r requirements-research.txt'")

try:
    from research.engine_lab import EngineError, UciProcess, validate_result
except ModuleNotFoundError:
    from engine_lab import EngineError, UciProcess, validate_result


NUMERIC_GO_FIELDS = {
    "movetime", "wtime", "btime", "winc", "binc", "movestogo",
    "depth", "nodes", "mate",
}


def parse_position(command: str) -> chess.Board:
    tokens = command.split()
    if len(tokens) < 2 or tokens[0] != "position":
        raise ValueError("expected a UCI position command")
    if tokens[1] == "startpos":
        board = chess.Board()
        cursor = 2
    elif tokens[1] == "fen":
        if len(tokens) < 8:
            raise ValueError("position fen requires six FEN fields")
        board = chess.Board(" ".join(tokens[2:8]))
        cursor = 8
    else:
        raise ValueError("only standard startpos and fen positions are supported")

    if cursor < len(tokens):
        if tokens[cursor] != "moves":
            raise ValueError("unexpected tokens after position")
        for move in tokens[cursor + 1:]:
            board.push_uci(move)

    if not board.is_valid():
        raise ValueError("position describes an invalid chess board")
    return board


def parse_go(command: str) -> tuple[dict[str, int], list[str] | None, set[str]]:
    tokens = command.split()
    values: dict[str, int] = {}
    flags: set[str] = set()
    searchmoves = None

    if "searchmoves" in tokens:
        index = tokens.index("searchmoves")
        searchmoves = tokens[index + 1:]
        if not searchmoves:
            raise ValueError("searchmoves requires at least one legal move")
        tokens = tokens[:index]

    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token in NUMERIC_GO_FIELDS and index + 1 < len(tokens):
            try:
                values[token] = int(tokens[index + 1])
            except ValueError as exc:
                raise ValueError(f"invalid go value for {token}") from exc
            index += 2
        else:
            flags.add(token)
            index += 1
    return values, searchmoves, flags


def allocate_time_ms(values: dict[str, int], flags: set[str], board: chess.Board,
                      default_ms: int, candidate_share: int) -> tuple[int, int]:
    if "movetime" in values:
        total_ms = values["movetime"]
    elif "infinite" in flags or "ponder" in flags:
        total_ms = 30_000
    elif "wtime" in values or "btime" in values:
        remaining = values.get("wtime" if board.turn == chess.WHITE else "btime", 0)
        increment = values.get("winc" if board.turn == chess.WHITE else "binc", 0)
        moves_to_go = max(1, values.get("movestogo", 30))
        if remaining <= 0:
            total_ms = 20
        else:
            expected = remaining / moves_to_go + increment * 0.75
            total_ms = int(min(expected, remaining * 0.12) * 0.90)
    elif "depth" in values:
        total_ms = max(500, min(10_000, values["depth"] * 150))
    elif "nodes" in values:
        total_ms = max(500, min(10_000, values["nodes"] // 20_000))
    else:
        total_ms = default_ms

    total_ms = max(20, total_ms)
    generation_ms = max(10, int(total_ms * candidate_share / 100))
    judge_ms = max(10, total_ms - generation_ms)
    return generation_ms, judge_ms


class PortfolioEngine:
    def __init__(self, stockfish_path: str, lc0_path: str, lc0_backend: str,
                 lc0_weights: str, timeout: float, default_movetime_ms: int):
        self.timeout = timeout
        self.default_movetime_ms = default_movetime_ms
        self.stockfish = UciProcess("stockfish", stockfish_path, timeout).__enter__()
        try:
            self.lc0 = UciProcess("lc0", lc0_path, timeout).__enter__()
        except Exception:
            self.stockfish.__exit__(None, None, None)
            raise

        self.options: dict[str, str] = {
            "Threads": "1",
            "Hash": "256",
            "MultiPV": "5",
            "CandidateTimeShare": "60",
            "UseLc0": "true",
            "Lc0Threads": "1",
            "Lc0Backend": lc0_backend,
            "Lc0WeightsFile": lc0_weights,
        }
        try:
            self.stockfish.set_option("Threads", 1)
            self.stockfish.set_option("Hash", 256)
            self.stockfish.set_option("MultiPV", 5)
            self.stockfish.set_option("UCI_ShowWDL", True)
            self.stockfish.ready()
            self.lc0.set_option("Threads", 1)
            self.lc0.set_option("MultiPV", 5)
            self.lc0.set_option("UCI_ShowWDL", True)
            if not self.lc0.set_option("Backend", lc0_backend):
                raise EngineError("Lc0 does not advertise the Backend option")
            if lc0_weights and not self.lc0.set_option("WeightsFile", lc0_weights):
                raise EngineError("Lc0 does not advertise the WeightsFile option")
            self.lc0.ready()
        except Exception:
            self.lc0.__exit__(None, None, None)
            self.stockfish.__exit__(None, None, None)
            raise
        self.board = chess.Board()
        self.new_game_pending = True
        self.state_lock = threading.Lock()
        self.output_lock = threading.Lock()
        self.search_thread: threading.Thread | None = None
        self.stop_event: threading.Event | None = None
        self.closed = False

    def emit(self, line: str) -> None:
        with self.output_lock:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()

    def stop_search(self, wait: bool = True) -> None:
        with self.state_lock:
            event = self.stop_event
            thread = self.search_thread
            active = thread is not None and thread.is_alive()
            if active and event is not None:
                event.set()

        if active:
            for engine in (self.stockfish, self.lc0):
                try:
                    engine.stop()
                except EngineError:
                    pass

        if wait and thread is not None and thread is not threading.current_thread():
            thread.join(timeout=self.timeout + 5)

    def set_option(self, name: str, value: str) -> None:
        known = {key.lower(): key for key in self.options}
        key = known.get(name.lower())
        if key is None:
            self.emit(f"info string unsupported option {name}")
            return
        if key in {"Threads", "Hash", "MultiPV", "CandidateTimeShare", "Lc0Threads"}:
            try:
                number = int(value)
            except ValueError:
                self.emit(f"info string invalid integer for {key}")
                return
            limits = {
                "Threads": (1, 128),
                "Hash": (1, 65536),
                "MultiPV": (1, 20),
                "CandidateTimeShare": (20, 80),
                "Lc0Threads": (1, 32),
            }
            low, high = limits[key]
            if not low <= number <= high:
                self.emit(f"info string {key} must be between {low} and {high}")
                return
            value = str(number)
        elif key == "UseLc0":
            value = "true" if value.lower() in {"true", "1", "yes"} else "false"
        elif key == "Lc0Backend" and value.lower() not in {"metal", "blas", "cuda", "opencl"}:
            self.emit("info string unsupported Lc0 backend")
            return
        self.options[key] = value
        if key in {"Threads", "Hash"}:
            self.stockfish.set_option(key, value)
        elif key == "MultiPV":
            self.stockfish.set_option("MultiPV", value)
            self.lc0.set_option("MultiPV", value)
        elif key == "Lc0Threads":
            self.lc0.set_option("Threads", value)
        elif key == "Lc0Backend":
            if not self.lc0.set_option("Backend", value):
                self.emit("info string Lc0 does not advertise Backend")
        elif key == "Lc0WeightsFile" and value:
            if not self.lc0.set_option("WeightsFile", value):
                self.emit("info string Lc0 does not advertise WeightsFile")

    def _engine_analysis(self, engine: UciProcess, fen: str, multipv: int,
                         movetime_ms: int, threads: int, hash_mb: int,
                         custom_options: dict[str, str], new_game: bool,
                         searchmoves: list[str] | None,
                         stop_event: threading.Event):
        try:
            result = engine.analyze(
                fen, multipv, movetime_ms, threads, hash_mb,
                custom_options, searchmoves, new_game, stop_event,
            )
            validate_result(result, chess.Board(fen), set(searchmoves) if searchmoves else None)
            return result
        except EngineError as exc:
            self.emit(f"info string {engine.name} analysis failed: {exc}")
            return None

    def _candidate_moves(self, results, board: chess.Board,
                         allowed: list[str] | None) -> list[str]:
        candidates: set[str] = set()
        allowed_set = set(allowed) if allowed else None
        for result in results:
            if result is None:
                continue
            roots = [result.bestmove]
            roots.extend(line["pv"][0] for line in result.lines if line["pv"])
            for token in roots:
                if token in {"(none)", "0000"} or token in candidates:
                    continue
                if allowed_set is not None and token not in allowed_set:
                    continue
                try:
                    board.parse_uci(token)
                except ValueError:
                    continue
                candidates.add(token)
        return sorted(candidates)

    def _emit_result(self, result, fallback: str | None = None) -> None:
        if result is None:
            move = fallback or "0000"
            self.emit(f"bestmove {move}")
            return
        for line in result.lines:
            parts = [
                "info", "depth", str(line["depth"]),
                "multipv", str(line["rank"]),
                "score", line["score_type"], str(line["score"]),
            ]
            if line.get("nodes") is not None:
                parts.extend(["nodes", str(line["nodes"])])
            if line.get("nps") is not None:
                parts.extend(["nps", str(line["nps"])])
            if line.get("wdl") is not None:
                parts.extend(["wdl", *(str(value) for value in line["wdl"])])
            parts.extend(["time", str(result.elapsed_ms), "pv", *line["pv"]])
            self.emit(" ".join(parts))
        best = result.bestmove
        if best in {"(none)", "0000", ""}:
            best = fallback or "0000"
        ponder = f" ponder {result.ponder}" if result.ponder else ""
        self.emit(f"bestmove {best}{ponder}")

    def _search(self, board: chess.Board, values: dict[str, int], flags: set[str],
                searchmoves: list[str] | None, new_game: bool,
                stop_event: threading.Event) -> None:
        fen = board.fen()
        threads = int(self.options["Threads"])
        lc0_threads = int(self.options["Lc0Threads"])
        hash_mb = int(self.options["Hash"])
        multipv = int(self.options["MultiPV"])
        candidate_share = int(self.options["CandidateTimeShare"])
        use_lc0 = self.options["UseLc0"] == "true"
        generation_ms, planned_judge_ms = allocate_time_ms(
            values, flags, board, self.default_movetime_ms, candidate_share,
        )

        generation_started = time.monotonic()
        with ThreadPoolExecutor(max_workers=2 if use_lc0 else 1) as pool:
            sf_future = pool.submit(
                self._engine_analysis, self.stockfish, fen, multipv, generation_ms,
                threads, hash_mb, {}, new_game, searchmoves, stop_event,
            )
            lc_future = None
            if use_lc0:
                lc_options = {"Backend": self.options["Lc0Backend"]}
                if self.options["Lc0WeightsFile"]:
                    lc_options["WeightsFile"] = self.options["Lc0WeightsFile"]
                lc_future = pool.submit(
                    self._engine_analysis, self.lc0, fen, multipv, generation_ms,
                    lc0_threads, hash_mb, lc_options, new_game, searchmoves, stop_event,
                )
            sf_result = sf_future.result()
            lc_result = lc_future.result() if lc_future is not None else None

        generation_elapsed_ms = round((time.monotonic() - generation_started) * 1000)
        candidates = self._candidate_moves([sf_result, lc_result], board, searchmoves)
        sf_fallback = sf_result.bestmove if sf_result is not None else (
            lc_result.bestmove if lc_result is not None else None
        )

        if stop_event.is_set():
            self.emit("info string portfolio stopped during candidate generation")
            self._emit_result(sf_result or lc_result, sf_fallback)
            return
        if not candidates:
            self.emit("info string no legal candidate moves were produced")
            self.emit("bestmove 0000")
            return
        if sf_result is None:
            self._emit_result(lc_result, sf_fallback)
            return

        judge_ms = max(10, min(planned_judge_ms,
                               generation_ms + planned_judge_ms - generation_elapsed_ms - 15))
        self.emit(
            f"info string portfolio candidates={len(candidates)} "
            f"generation_ms={generation_elapsed_ms} judge_ms={judge_ms}"
        )
        judge = self._engine_analysis(
            self.stockfish, fen, min(multipv, len(candidates)), judge_ms,
            threads, hash_mb, {}, False, candidates, stop_event,
        )
        self._emit_result(judge, sf_fallback)

    def start_search(self, command: str) -> None:
        self.stop_search(wait=True)
        try:
            values, searchmoves, flags = parse_go(command)
        except ValueError as exc:
            self.emit(f"info string invalid go command: {exc}")
            self.emit("bestmove 0000")
            return

        with self.state_lock:
            event = threading.Event()
            new_game = self.new_game_pending
            self.new_game_pending = False
            board = self.board.copy()
            self.stop_event = event
            self.search_thread = threading.Thread(
                target=self._search,
                args=(board, values, flags, searchmoves, new_game, event),
                daemon=True,
            )
            self.search_thread.start()

    def handle(self, command: str) -> bool:
        command = command.strip()
        if not command:
            return True
        if command == "uci":
            self.emit("id name Stockfish-Lc0 Candidate Portfolio")
            self.emit("id author Engine Strength Lab")
            self.emit("option name Threads type spin default 1 min 1 max 128")
            self.emit("option name Hash type spin default 256 min 1 max 65536")
            self.emit("option name MultiPV type spin default 5 min 1 max 20")
            self.emit("option name CandidateTimeShare type spin default 60 min 20 max 80")
            self.emit("option name UseLc0 type check default true")
            self.emit("option name Lc0Threads type spin default 1 min 1 max 32")
            self.emit("option name Lc0Backend type combo default metal var metal var blas var cuda var opencl")
            self.emit(f"option name Lc0WeightsFile type string default {self.options['Lc0WeightsFile']}")
            self.emit("uciok")
        elif command == "isready":
            with self.state_lock:
                active = self.search_thread is not None and self.search_thread.is_alive()
            if not active:
                self.stockfish.ready()
                self.lc0.ready()
            self.emit("readyok")
        elif command.startswith("setoption name "):
            self.stop_search(wait=True)
            body = command[len("setoption name "):]
            if " value " in body:
                name, value = body.split(" value ", 1)
            else:
                name, value = body, ""
            self.set_option(name, value)
        elif command == "ucinewgame":
            self.stop_search(wait=True)
            self.new_game_pending = True
        elif command.startswith("position "):
            self.stop_search(wait=True)
            try:
                self.board = parse_position(command)
            except (ValueError, IndexError) as exc:
                self.emit(f"info string invalid position: {exc}")
        elif command.startswith("go"):
            self.start_search(command)
        elif command == "stop":
            self.stop_search(wait=False)
        elif command == "quit":
            self.stop_search(wait=True)
            self.close()
            return False
        elif command == "ponderhit":
            self.emit("info string ponderhit is not supported")
        return True

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.stop_search(wait=True)
        self.lc0.__exit__(None, None, None)
        self.stockfish.__exit__(None, None, None)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stockfish", type=Path, default=Path("src/stockfish"))
    parser.add_argument("--lc0", default="lc0", help="Lc0 executable path or PATH name")
    parser.add_argument("--lc0-backend", default="metal")
    parser.add_argument("--lc0-weights", default="")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--default-movetime-ms", type=int, default=1000)
    args = parser.parse_args()

    stockfish_path = args.stockfish.expanduser().resolve()
    if not stockfish_path.is_file():
        parser.error(f"Stockfish executable does not exist: {stockfish_path}")
    lc0_resolved = shutil.which(args.lc0) if not Path(args.lc0).expanduser().is_file() else str(Path(args.lc0).expanduser().resolve())
    if not lc0_resolved:
        parser.error(f"Lc0 executable not found: {args.lc0}")
    if args.timeout <= 0 or args.default_movetime_ms <= 0:
        parser.error("timeout and default-movetime-ms must be positive")

    try:
        engine = PortfolioEngine(
            str(stockfish_path), lc0_resolved, args.lc0_backend,
            args.lc0_weights, args.timeout, args.default_movetime_ms,
        )
    except (EngineError, OSError) as exc:
        print(f"portfolio startup failed: {exc}", file=sys.stderr)
        return 2

    try:
        for line in sys.stdin:
            if not engine.handle(line):
                break
    finally:
        engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
