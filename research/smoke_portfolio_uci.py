#!/usr/bin/env python3
"""Smoke-test the portfolio UCI adapter with real Stockfish and Lc0 child engines."""
from __future__ import annotations

import argparse
import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import chess


def read_lines(stream, output: queue.Queue[str | None]) -> None:
    try:
        for line in stream:
            output.put(line.rstrip("\r\n"))
    finally:
        output.put(None)


def wait_for(lines: queue.Queue[str | None], predicate, timeout: float,
             collected: list[str]) -> str:
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("timed out waiting for portfolio UCI response")
        try:
            line = lines.get(timeout=remaining)
        except queue.Empty as exc:
            raise TimeoutError("timed out waiting for portfolio UCI response") from exc
        if line is None:
            raise RuntimeError("portfolio process exited before completing the UCI response")
        collected.append(line)
        if predicate(line):
            return line


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stockfish", type=Path, required=True)
    parser.add_argument("--lc0", required=True)
    parser.add_argument("--lc0-backend", default="metal")
    parser.add_argument("--lc0-weights", required=True)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    wrapper = Path(__file__).with_name("portfolio_engine.py")
    command = [
        sys.executable, str(wrapper),
        "--stockfish", str(args.stockfish.resolve()),
        "--lc0", args.lc0,
        "--lc0-backend", args.lc0_backend,
        "--lc0-weights", args.lc0_weights,
        "--timeout", "60",
    ]
    proc = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, bufsize=1,
    )
    assert proc.stdin and proc.stdout and proc.stderr
    lines: queue.Queue[str | None] = queue.Queue()
    stderr_lines: list[str] = []
    stdout_reader = threading.Thread(target=read_lines, args=(proc.stdout, lines), daemon=True)
    stderr_reader = threading.Thread(
        target=lambda: stderr_lines.extend(line.rstrip() for line in proc.stderr),
        daemon=True,
    )
    stdout_reader.start()
    stderr_reader.start()

    collected: list[str] = []
    started = time.monotonic()
    try:
        proc.stdin.write("uci\n")
        proc.stdin.flush()
        wait_for(lines, lambda line: line == "uciok", args.timeout, collected)
        if not any(line.startswith("option name CandidateTimeShare ") for line in collected):
            raise AssertionError("portfolio adapter did not advertise CandidateTimeShare")

        for setting in (
            "setoption name Threads value 1",
            "setoption name Hash value 64",
            "setoption name MultiPV value 3",
            "setoption name CandidateTimeShare value 60",
        ):
            proc.stdin.write(setting + "\n")
        proc.stdin.write("isready\n")
        proc.stdin.flush()
        wait_for(lines, lambda line: line == "readyok", args.timeout, collected)

        proc.stdin.write("ucinewgame\nposition startpos\ngo movetime 1200\n")
        proc.stdin.flush()
        wait_for(lines, lambda line: line.startswith("bestmove "), args.timeout, collected)
        best_line = next(line for line in reversed(collected) if line.startswith("bestmove "))
        bestmove = best_line.split()[1]
        board = chess.Board()
        move = chess.Move.from_uci(bestmove)
        if move not in board.legal_moves:
            raise AssertionError(f"portfolio returned illegal move {bestmove}")
        if not any("portfolio candidates=" in line for line in collected):
            raise AssertionError("portfolio did not report a candidate union")

        elapsed_ms = round((time.monotonic() - started) * 1000)
        report = {
            "status": "passed",
            "bestmove": bestmove,
            "elapsed_ms": elapsed_ms,
            "backend": args.lc0_backend,
            "weights_file": args.lc0_weights,
            "uci_output": collected,
        }
        output = args.output.expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 0
    except Exception:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        raise
    finally:
        if proc.poll() is None:
            try:
                proc.stdin.write("quit\n")
                proc.stdin.flush()
                proc.wait(timeout=5)
            except (BrokenPipeError, subprocess.TimeoutExpired):
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        stdout_reader.join(timeout=1)
        stderr_reader.join(timeout=1)


if __name__ == "__main__":
    raise SystemExit(main())
