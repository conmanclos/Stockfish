#!/usr/bin/env python3
"""Run a controlled paired baseline-vs-candidate match with Fastchess."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shlex
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_command(args: argparse.Namespace, pgn_path: Path, log_path: Path) -> list[str]:
    command = [
        str(args.fastchess),
        "-engine", f"cmd={args.baseline}", "name=Baseline", f"dir={args.baseline.parent}",
        "-engine", f"cmd={args.candidate}", "name=Candidate", f"dir={args.candidate.parent}",
        "-each", f"tc={args.tc}", f"option.Threads={args.threads}",
        f"option.Hash={args.hash_mb}",
        "-openings", f"file={args.openings}", "format=epd", "order=random",
        "-rounds", str(args.rounds), "-repeat",
        "-concurrency", str(args.concurrency), "-srand", str(args.seed),
        "-maxmoves", str(args.max_moves),
        "-resign", "movecount=3", "score=700", "twosided=true",
        "-draw", "movenumber=34", "movecount=8", "score=20",
        "-pgnout", f"file={pgn_path}", "notation=uci", "append=false",
        "nodes=true", "nps=true", "pv=true",
        "-log", f"file={log_path}", "level=info", "append=false",
        "-report", "penta=true", "-ratinginterval", "10", "-show-latency",
        "-event", "Stockfish Engine Strength Lab", "-strict",
    ]
    if not args.no_sprt:
        command.extend([
            "-sprt", f"elo0={args.elo0}", f"elo1={args.elo1}",
            f"alpha={args.alpha}", f"beta={args.beta}", "model=normalized",
        ])
    return command


def run_capture(command: list[str], timeout: int = 30) -> dict:
    try:
        result = subprocess.run(
            command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            timeout=timeout, check=False,
        )
        return {"returncode": result.returncode, "output": result.stdout}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"returncode": None, "output": "", "error": str(exc)}


def stream_match(command: list[str], log_path: Path) -> int:
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
        assert process.stdout is not None
        for line in process.stdout:
            print(line, end="", flush=True)
            log.write(line)
        return process.wait()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fastchess", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--openings", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--tc", default="10+0.1", help="Fastchess time control, e.g. 10+0.1")
    parser.add_argument("--rounds", type=int, default=100000,
                        help="Maximum paired rounds; Fastchess stops earlier when SPRT decides")
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--hash-mb", type=int, default=256)
    parser.add_argument("--seed", type=int, default=20261216)
    parser.add_argument("--max-moves", type=int, default=400)
    parser.add_argument("--elo0", type=float, default=0.0)
    parser.add_argument("--elo1", type=float, default=2.0)
    parser.add_argument("--alpha", type=float, default=0.05)
    parser.add_argument("--beta", type=float, default=0.05)
    parser.add_argument("--no-sprt", action="store_true",
                        help="Run the requested rounds as a pilot without a strength decision")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print the exact command without running compliance or games")
    args = parser.parse_args()

    for name in ("fastchess", "baseline", "candidate", "openings"):
        path = getattr(args, name).expanduser().resolve()
        setattr(args, name, path)
        if not path.is_file():
            parser.error(f"{name} file does not exist: {path}")
    for name in ("fastchess", "baseline", "candidate"):
        path = getattr(args, name)
        if not os.access(path, os.X_OK):
            parser.error(f"{name} file is not executable: {path}")
    if min(args.rounds, args.concurrency, args.threads, args.hash_mb, args.max_moves) < 1:
        parser.error("rounds, concurrency, threads, hash-mb, and max-moves must be positive")
    if not args.no_sprt and (args.elo1 <= args.elo0 or not (0 < args.alpha < 1) or not (0 < args.beta < 1)):
        parser.error("SPRT requires elo1 > elo0 and alpha/beta strictly between 0 and 1")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output_dir = (args.output_dir or Path("research/results") / f"match-{stamp}").expanduser().resolve()
    pgn_path = output_dir / "games.pgn"
    log_path = output_dir / "fastchess.log"
    command = build_command(args, pgn_path, log_path)

    if args.dry_run:
        print(shlex.join(command))
        return 0

    output_dir.mkdir(parents=True, exist_ok=True)
    version = run_capture([str(args.fastchess), "-version"])
    compliance = {}
    for label, engine in (("baseline", args.baseline), ("candidate", args.candidate)):
        result = run_capture([str(args.fastchess), "--compliance", str(engine)], timeout=120)
        (output_dir / f"{label}-compliance.txt").write_text(result["output"], encoding="utf-8")
        compliance[label] = {
            "returncode": result["returncode"],
            "output_file": f"{label}-compliance.txt",
            "error": result.get("error"),
        }
        if result["returncode"] != 0:
            manifest = {
                "status": "compliance_failed",
                "engine": label,
                "compliance": compliance,
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
            }
            (output_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
            print(f"ERROR: {label} engine failed Fastchess UCI compliance.")
            return 2

    manifest = {
        "status": "running",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "host": {"platform": platform.platform(), "machine": platform.machine()},
        "fastchess": {"path": str(args.fastchess), "version": version["output"].strip(),
                      "sha256": sha256_file(args.fastchess)},
        "baseline": {"path": str(args.baseline), "sha256": sha256_file(args.baseline)},
        "candidate": {"path": str(args.candidate), "sha256": sha256_file(args.candidate)},
        "openings": {"path": str(args.openings), "sha256": sha256_file(args.openings)},
        "settings": {
            "tc": args.tc, "rounds": args.rounds, "paired_games_per_round": 2,
            "concurrency": args.concurrency, "threads_per_engine": args.threads,
            "hash_mb_per_engine": args.hash_mb, "seed": args.seed,
            "max_moves": args.max_moves, "sprt": not args.no_sprt,
            "sprt_bounds": None if args.no_sprt else {
                "elo0": args.elo0, "elo1": args.elo1,
                "alpha": args.alpha, "beta": args.beta, "model": "normalized",
            },
        },
        "compliance": compliance,
        "command": command,
        "artifacts": ["fastchess.log", "games.pgn", "baseline-compliance.txt",
                      "candidate-compliance.txt"],
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Starting paired match. Results: {output_dir}")
    returncode = stream_match(command, log_path)
    manifest["status"] = "process_completed" if returncode == 0 else "process_failed"
    manifest["fastchess_returncode"] = returncode
    manifest["finished_at_utc"] = datetime.now(timezone.utc).isoformat()
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Match artifacts: {output_dir}")
    if returncode == 0 and not args.no_sprt:
        print("Fastchess exited successfully. Inspect its SPRT result in fastchess.log; a completed run is not automatically a pass.")
    return returncode


if __name__ == "__main__":
    raise SystemExit(main())
