# Initial Architecture Decision Record

**Status:** Accepted for the first research-platform milestone  
**Date:** 2026-12-16  
**Branch:** `feat/engine-strength-lab`

## Decision

Build a small, reproducible UCI experiment harness before integrating a permanent multi-engine coordinator, opponent simulator, LLM judge, or learned move ranker.

The first harness treats each engine as an independent source of candidate moves and principal variations. It splits one configured total requested movetime evenly across participating engines, validates every reported best move and every PV against the supplied FEN, preserves each engine's original score representation, and aggregates candidates using ordinal rank points only. This is a wall-time allocation, not a node or CPU-cycle budget; engine thread count and hardware determine actual compute consumption.

## Why this is the first step

- The repository already contains substantial upstream correctness and instrumented UCI tests; replacing or duplicating those tests would add little value.
- The current branch has a preserved Stockfish baseline and a documented paired-game strength-validation standard.
- Engine centipawn scales and WDL models are not guaranteed to be calibrated across engines. Averaging their raw scores would create false precision.
- Multi-engine overhead can reduce the search available to each engine. We need a measured equal-resource comparison before adopting a swarm.
- Candidate aggregation is testable independently from move selection. The harness does not claim that a portfolio ranking proves the strongest move.

## Alternatives considered

1. **Immediately integrate three engines and a central judge.** Rejected: adds process, memory, scheduling, and calibration complexity before diversity has been shown to help.
2. **Modify Stockfish search/evaluation immediately.** Deferred: no verified source-level strength gain has been established, and changing hot-path code before a repeatable experiment harness makes attribution harder.
3. **Use an LLM as move judge.** Rejected for move selection: an LLM is not a legal move generator or tactical proof system. It may later assist research documentation only.
4. **Use a neural candidate ranker now.** Deferred until a clean dataset, leakage-safe split, and simple baseline exist.

## Initial acceptance criteria

- UCI handshake and readiness complete within a bounded timeout.
- Engine analyses run with explicit per-engine Threads, Hash, MultiPV, and an equal share of one total configured requested movetime budget.
- Best moves and complete reported PVs are legal from the input position.
- Original engine score type/value, depth, PV, and elapsed time are retained.
- Cross-engine aggregation uses ranks, not mixed centipawn or mate scores.
- Failures and timeouts stop the run with a non-zero exit code.
- No Stockfish search/evaluation source is modified by this milestone.

## Reconsideration triggers

Replace or extend this design if controlled experiments show that a different candidate-generation, calibration, or search-coordination method improves playing strength at the same explicitly measured compute budget (not merely equal wall-clock movetime). A component that fails to improve measured results should remain optional or be removed.
