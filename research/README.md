# Research harness

Install the research dependency:

```bash
python3 -m pip install -r requirements-research.txt
```

Run one or more independent UCI engines against the same FEN:

```bash
python3 research/engine_lab.py \
  --fen "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1" \
  --engine "stockfish=src/stockfish" \
  --multipv 5 --total-budget-ms 1500 --threads 1 --hash-mb 256
```

Repeat `--engine "name=/absolute/path/to/engine"` for each engine. The total search-time budget is divided evenly across engines, so adding engines does not silently multiply the configured search-time budget. Engine startup and protocol overhead are additional. Use `--json` for structured output.

The portfolio score is ordinal rank points, not centipawns. Each engine's raw score, depth, PV, and timing are retained separately. The harness validates best moves and PVs against the supplied FEN. Its ranking is candidate prioritization only; it is not a replacement for tactical verification or paired-game strength testing.

Run the existing UCI compliance and perft tests separately; this harness does not replace upstream tests.


## Harness unit tests

```bash
python3 -m pip install -r requirements-research.txt
python3 -m unittest discover -s tests -p 'test_engine_lab.py' -v
```
