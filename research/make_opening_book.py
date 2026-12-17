#!/usr/bin/env python3
"""Generate a small deterministic EPD opening suite from SAN move lines."""
from __future__ import annotations

import argparse
from pathlib import Path

import chess


def generate_epd(source: Path) -> list[str]:
    records = []
    for line_number, raw in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "|" not in line:
            raise ValueError(f"line {line_number}: expected NAME|SAN MOVES")
        name, moves = (part.strip() for part in line.split("|", 1))
        if not name or not moves:
            raise ValueError(f"line {line_number}: opening name and moves are required")
        board = chess.Board()
        for ply, san in enumerate(moves.split(), 1):
            try:
                board.push_san(san)
            except ValueError as exc:
                raise ValueError(f"line {line_number}, ply {ply} ({san}): {exc}") from exc
            if board.is_game_over(claim_draw=False):
                raise ValueError(f"line {line_number}: opening reaches a terminal position at ply {ply}")
        records.append(board.epd(id=f'"{name}"'))
    if not records:
        raise ValueError("opening source contains no positions")
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=Path("research/opening_lines.txt"))
    parser.add_argument("--output", type=Path, default=Path("research/openings.epd"))
    args = parser.parse_args()
    records = generate_epd(args.input.expanduser())
    output = args.output.expanduser()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(records) + "\n", encoding="utf-8")
    print(f"Wrote {len(records)} validated opening positions to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
