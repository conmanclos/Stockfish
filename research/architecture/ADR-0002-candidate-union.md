# ADR-0002: Cross-engine candidate union with Stockfish re-search

**Status:** Accepted for research prototyping; not approved as a stronger playing configuration  
**Date:** 2026-12-17

## Decision

Use Stockfish and Leela Chess Zero as independent candidate generators. Collect each engine's legal best move and top MultiPV root moves, form a deduplicated union, and let Stockfish re-search that union using UCI `searchmoves`.

Do not average centipawn or mate scores across engines. Their evaluation scales and search behavior are not calibrated to one another.

## Apple Silicon pilot

The integration workflow ran on an Apple Silicon macOS runner with:

- Stockfish built for `ARCH=apple-silicon`.
- Lc0 0.32.1 from Homebrew.
- Lc0 `Backend=metal` and the Homebrew-provided network file `42850.pb.gz` (network ID 753723).
- Ten opening positions.
- MultiPV 3.
- 500 ms per candidate generator, followed by a 250 ms Stockfish constrained re-search.

Final repeat-run report:

| Metric | Result |
|---|---:|
| Positions | 10 |
| Stockfish/Lc0 best-move agreement | 60% |
| Mean candidate union size | 4.1 |
| Mean pairwise Jaccard overlap | 0.49 |
| Positions with candidates outside Stockfish's top three | 9/10 |
| Positions where the judge selected a new Lc0-only candidate | 0/10 |
| Positions where the judge changed Stockfish's original best move | 3/10 |

The three changed decisions are not proof of improvement. In this pilot, the judge did not select a move that was absent from Stockfish's original top-three set.

## Interpretation

Lc0 supplies genuine candidate diversity. This justifies further testing of a portfolio architecture, but the pilot does not show that Lc0 improves playing strength. The sample is small, the network is a convenient Homebrew default rather than a deliberately selected strongest network, and the judge budget is short.

The analysis runner currently searches the generators sequentially to enforce an explicit total search-time budget. A live portfolio adapter may run CPU Stockfish and Metal Lc0 concurrently, but it must still be compared against standalone Stockfish at the same wall-clock budget and under controlled resource conditions.

## Next experiments

1. Build a persistent UCI portfolio adapter with Stockfish as the final judge.
2. Make candidate-generation and judge time shares configurable.
3. Run a larger, stratified position suite with a pinned Lc0 network.
4. Compare baseline Stockfish, candidate-union Stockfish, and any alternative policy using identical total move-time budgets.
5. Run paired Fastchess matches with SPRT before claiming an Elo gain.

The production default remains standalone Stockfish until match results justify changing it.
