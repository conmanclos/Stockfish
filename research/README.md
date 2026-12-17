# Research harness

Install the optional research dependency:

```bash
python3 -m pip install -r requirements-research.txt
```

Run one or more independent UCI engines against the same FEN:

```bash
python3 research/engine_lab.py \
  --fen "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1" \
  --engine "stockfish=src/stockfish" \
  --multipv 5 --movetime-ms 1500 --threads 1 --hash-mb 256
```

Repeat `--engine "name=/absolute/path/to/engine"` for each engine. Use `--json` for structured output.

The initial portfolio score is ordinal rank points, not centipawns. Each engine's raw score, depth, PV, and timing are retained separately. This is candidate prioritization only; it is not a replacement for tactical verification or paired-game strength testing.

Run the existing UCI compliance and perft tests separately; this harness does not replace upstream tests.
