# Engine Strength Lab

This branch is the experimental track for a Stockfish-derived engine that aims to outperform the matching official Stockfish baseline.

## Starting point

- Upstream baseline: `official-stockfish/Stockfish`
- Baseline commit: `84eda064146c63fa3b75464ad423d6bffce4d659` (2026-12-13)
- Experiments must remain on this branch until they pass correctness, speed, and playing-strength tests.
- Keep the official engine available as an unchanged opponent and fallback.

## Definition of success

A change is not an improvement merely because it reports more nodes per second or wins a few casual games.

For every candidate:
1. Build candidate and baseline with equivalent compiler settings and CPU targets.
2. Run the same fixed-position benchmark and record nodes, NPS, depth, and elapsed time.
3. Run UCI/protocol and perft correctness tests.
4. Run paired self-play games with colors reversed, fixed openings, identical hardware, time controls, hash, and thread count.
5. Estimate Elo and confidence interval; retain a change only when the evidence supports a real gain and no unacceptable speed regression.

## Work sequence

### Phase 0 — Reproducible baseline
- Record CPU model, core topology, OS, compiler, build flags, network file/hash, Threads, Hash, and benchmark output.
- Produce a native optimized build using the project's supported profile-build workflow.
- Save the official baseline binary and its exact commit.

### Phase 1 — Low-risk speed
- Verify the build targets the actual CPU instruction set.
- Profile search, move generation, NNUE evaluation, transposition-table access, and thread synchronization.
- Change one hot path at a time; benchmark before and after.
- Do not trade away playing strength for raw NPS.

### Phase 2 — Search experiments
- Explore move ordering, pruning/reduction margins, time management, transposition-table behavior, and parallel search.
- Keep experiments isolated and parameterized where practical.
- Use paired self-play and SPRT-style statistical testing before accepting changes.

### Phase 3 — Evaluation and training
- Only after the search pipeline is measurable, investigate NNUE architecture, feature sets, training data, and quantization.
- Treat network training as a separate reproducible pipeline with versioned datasets, recipes, and network hashes.
- Do not replace the upstream network without a controlled strength test.

### Phase 4 — Tournament validation
- Test against the exact official baseline at multiple time controls and thread/hash settings.
- Include tactical, positional, endgame, and opening-diverse test suites.
- Claim superiority only after statistically significant match results across repeatable conditions.

## Guardrails

- Never edit `master` for experiments.
- Preserve UCI compatibility.
- Keep upstream attribution and GPL-3.0 obligations intact; distribute corresponding source for modified binaries.
- No unmeasured piles of search tweaks. One hypothesis, one change, one benchmark, one match result.
