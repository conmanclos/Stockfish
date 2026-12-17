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

The portfolio score is ordinal rank points, not centipawns. The report also includes per-engine root candidate sets, pairwise Jaccard overlap, shared candidates, and best-move agreement. These metrics show whether engines actually contribute different candidates; diversity alone is not evidence of stronger play. Each engine's raw score, depth, PV, timing, advertised UCI options, and successfully configured options are retained separately. Unsupported options are not sent blindly; WDL output is enabled automatically when the engine advertises `UCI_ShowWDL`. The harness validates best moves and PVs against the supplied FEN. Its ranking is candidate prioritization only; it is not a replacement for tactical verification or paired-game strength testing.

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

GitHub Actions runs the unit tests and a fake-UCI end-to-end protocol test on Ubuntu and macOS with Python 3.11 and 3.12. It also builds the unchanged Stockfish source, runs a real analysis and baseline capture, builds a pinned Fastchess revision, and runs a two-game identical-engine plumbing match. The identical-engine match validates the tournament workflow only; it is not a strength result.

## Paired playing-strength tests

Generate the small pilot opening suite:

```bash
python3 research/make_opening_book.py
```

Run a paired baseline-versus-candidate SPRT match (replace the paths with your actual binaries and Fastchess executable):

```bash
python3 research/run_strength_test.py \
  --fastchess /path/to/fastchess \
  --baseline /path/to/stockfish-baseline \
  --candidate /path/to/stockfish-candidate \
  --openings research/openings.epd \
  --tc 10+0.1 --rounds 100000 --concurrency 1 \
  --threads 1 --hash-mb 256
```

The runner checks UCI compliance for both binaries before starting, then uses paired color-reversed games, the same opening positions, equal engine settings, a fixed random seed, pentanomial reporting, PGN export, and a normalized SPRT with default bounds of 0 and +2 Elo (alpha/beta 0.05). It streams the match output and saves a manifest, logs, PGN, and compliance reports under `research/results/`.

For a short plumbing-only pilot, add `--no-sprt --rounds 20`. A pilot is not a strength result. The ten-line opening suite in this repository is for validating the workflow, not for a final superiority claim; final tests should use a large, diverse, established opening book and enough games to reach a statistical decision. Never compare binaries built with different networks, compiler settings, CPU targets, Threads, Hash, or time controls.

The Fastchess runner follows the documented paired-game, opening-book, PGN, and SPRT controls. See the [Fastchess manual](https://github.com/Disservin/fastchess/blob/master/man.md) for the full option reference.
## Multi-position candidate-diversity experiments

Generate the pilot EPD suite and run multiple UCI engines over every position:

```bash
python3 research/make_opening_book.py
python3 research/run_suite.py \
  --epd research/openings.epd \
  --engine stockfish=src/stockfish \
  --engine lc0=/path/to/lc0 \
  --engine-option lc0:Backend=metal \
  --engine-option lc0:WeightsFile=/path/to/network.pb.gz \
  --multipv 5 --total-budget-ms 6000 --threads 1 --hash-mb 256 \
  --output research/results/candidate-diversity.json
```

The total requested movetime is per position and is split evenly across engines. With two engines and a 6,000 ms budget, each receives 3,000 ms per position. The suite report preserves each engine's raw scores and PVs, then summarizes best-move agreement, candidate-union size, and pairwise Jaccard overlap across the suite.

Engine-specific settings use `--engine-option ENGINE:OPTION=VALUE`. The harness only sends options the engine advertises and fails if an explicitly requested option is unsupported. This is how to select an Lc0 backend and pin its weights file; backend availability depends on the particular Lc0 build. Lc0 documents `WeightsFile`, `Backend`, `Threads`, `NNCacheSize`, and related UCI controls in its [option reference](https://lczero.org/dev/wiki/lc0-options/). Its Apple-device backends include Metal and ongoing CoreML work, as described in the [2026 backend roadmap](https://lczero.org/contribute/gsoc/2026/).

Candidate diversity is a diagnostic, not a move-selection policy or strength result. Only paired Fastchess games can establish whether using the candidates improves playing strength.
## Candidate-union verification

After a multi-engine suite, re-search the union of its top candidates with Stockfish itself:

```bash
python3 research/verify_candidate_union.py \
  --suite research/results/candidate-diversity.json \
  --judge src/stockfish --reference-engine stockfish \
  --candidate-rank 5 --judge-time-ms 1000 --max-multipv 10 \
  --threads 1 --hash-mb 256 --output research/results/verified-candidates.json
```

This does not average Stockfish and Lc0 scores. It extracts legal root moves, constrains the judge engine with UCI `searchmoves`, and lets the judge rank that union using its own evaluation. The report identifies moves absent from the reference engine's original top-N and whether the judge selects any of them. This is still an analysis diagnostic, not a strength result; the complete policy must win paired games.

## One-command Apple Silicon portfolio run

On macOS with Homebrew and an optimized `src/stockfish` binary, run:

```bash
bash research/run_m1_portfolio.sh
```

The script installs the Homebrew Lc0 package if it is missing, locates its bundled network, selects the Metal backend, generates the pilot opening suite, and runs the multi-position candidate-diversity analysis. Set `STOCKFISH_BIN` to use another Stockfish binary, or `LC0_WEIGHTS` to pin a different Lc0 network. The bundled Homebrew network is a convenient smoke-test default, not a claim that it is the strongest available Lc0 network.