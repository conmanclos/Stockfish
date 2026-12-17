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

Repeat `--engine "name=/absolute/path/to/engine"` for each engine. The configured total movetime is divided evenly across engines, so adding engines does not silently multiply the requested search wall-time. This is not a node or CPU-cycle budget: `--threads` controls parallelism per engine, and actual CPU consumption depends on each engine and hardware. Engine startup and protocol overhead are additional. Use `--json` for structured output, or `--output report.json` to persist the complete report.

The portfolio score is ordinal rank points, not centipawns. Each engine's raw score, depth, PV, timing, advertised UCI options, and successfully configured options are retained separately. Unsupported options are not sent blindly; WDL output is enabled automatically when the engine advertises `UCI_ShowWDL`. The harness validates best moves and PVs against the supplied FEN. Its ranking is candidate prioritization only; it is not a replacement for tactical verification or paired-game strength testing.

Run the existing UCI compliance and perft tests separately; this harness does not replace upstream tests.

## Capture a reproducible local baseline

After building the engine with the native optimized configuration described in `M1-PRO-BUILD.md`, run:

```bash
python3 research/capture_baseline.py --engine src/stockfish
```

The script writes a timestamped directory under `research/results/` containing the binary SHA-256, source commit/branch/working-tree state, CPU and OS metadata, compiler output, UCI identity/options, NNUE network filenames and hashes when available, and the complete built-in bench output plus parsed nodes/time/NPS. Use `--output-dir /path/to/baseline` to choose another destination. The built-in bench is a performance fingerprint, not a playing-strength or Elo result.


## Harness tests and CI

```bash
python3 -m pip install -r requirements-research.txt
python3 -m unittest discover -s tests -p 'test_engine_lab.py' -v
python3 research/capture_baseline.py --help
```

GitHub Actions runs the unit tests and a fake-UCI end-to-end protocol test on Ubuntu and macOS with Python 3.11 and 3.12. The test engine verifies the handshake, readiness, search response, identity capture, PV parsing, and orderly process shutdown.
