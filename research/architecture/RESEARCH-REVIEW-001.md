# Research review: candidate architectures

**Date:** 2026-12-16  
**Scope:** Initial architecture selection for the Stockfish Engine Strength Lab

## Stockfish

The existing codebase remains the primary baseline and first optimization target. Its alpha-beta/PVS search, NNUE evaluation, move ordering, transposition table, reductions, and pruning are already a highly optimized integrated system. Any source modification must be isolated and tested as a patch against the exact unchanged baseline. A speed benchmark alone is not a strength result.

## Leela Chess Zero

Lc0 is a genuinely different search/evaluation family: neural policy/value inference guides MCTS/PUCT rather than Stockfish's conventional alpha-beta search. The current Lc0 developer overview describes multiple search algorithms (including classic MCTS, DAG-preview, policyhead, valuehead, and lc3 in development) and multiple neural-network backends. This makes Lc0 a useful diversity candidate, but its inference throughput and network/backend configuration on this M1 Pro must be measured before allocating it a permanent role. Lc0's 2026 contributor roadmap specifically calls out improving its Metal and CoreML backends for Apple devices, so Apple Silicon support is an active engineering area rather than a reason to assume that the default backend is already optimal.

Sources:
- https://lczero.org/dev/overview/
- https://lczero.org/dev/lc0/architecture/
- https://lczero.org/dev/backend/
- https://lczero.org/contribute/gsoc/2026/

## Ethereal

Ethereal is a UCI alpha-beta engine with neural-network positional evaluation, not a fundamentally independent MCTS approach. Its public repository says NNUE-era distribution moved to a commercial model, while the repository source is GPL-3.0. The README describes OpenBench as its primary testing platform. Its code and UCI protocol are useful for studying independent alpha-beta implementation choices, but its network availability, network license, and practical strength/build availability must be verified separately before treating it as a drop-in engine.

Sources:
- https://github.com/AndyGrant/Ethereal
- https://github.com/AndyGrant/Ethereal/blob/master/src/uci.c

## Competitive testing

Stockfish's Fishtest methodology uses sequential statistical testing and paired engine matches rather than NPS or a small casual sample. The current official documentation describes SPRT/GSPRT-style decisions and a two-stage test process. This is the correct model for later strength claims. The local harness is only for collecting and validating candidate analyses; it does not replace Fastchess tournaments or Fishtest-quality statistical validation.

Sources:
- https://official-stockfish.github.io/docs/fishtest-wiki/Creating-my-first-test.html
- https://official-stockfish.github.io/docs/fishtest-wiki/Fishtest-FAQ.html
- https://official-stockfish.github.io/docs/fishtest-wiki/Fishtest-Mathematics.html

## Current architecture conclusion

Do not start by launching three full-strength engines concurrently or building a learned judge. The first useful experiment is to measure whether candidate diversity changes the candidate set and whether rank-only aggregation can be validated against a standalone Stockfish decision under a fixed total requested-movetime budget, followed by a later experiment that normalizes actual compute (nodes, CPU time, and hardware utilization). Wall-clock movetime alone is not a complete compute-equivalence measure. Lc0 is the most structurally distinct candidate to investigate first. Ethereal is a secondary alpha-beta comparator, conditional on its network/build availability and licensing. The default validated playing configuration remains the preserved Stockfish baseline until paired-game evidence says otherwise.

## Next experiments

1. Validate the harness with the existing Stockfish baseline and a second Stockfish build, ensuring the report is deterministic enough to reproduce.
2. Add Lc0 only after confirming an M1-compatible backend and a fixed network artifact.
3. Compare candidate overlap, best-move agreement, PV diversity, and per-engine runtime at equal aggregate search-time budgets.
4. Only if candidate diversity is meaningful, test a deeper challenger-analysis policy; keep the standalone baseline as the move-selection control.
5. Run Fastchess paired games before integrating any candidate-selection change into live play.
