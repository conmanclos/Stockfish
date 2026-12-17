# ADR-0003: Reject the dual-perspective NNUE accumulator scan optimization

**Status:** Rejected and reverted  
**Date:** 2026-12-17

## Hypothesis

The profile identified `AccumulatorStack::evaluate` as a hot path. A proposed change replaced two independent reverse walks with one shared reverse traversal that located the last usable accumulator for both perspectives.

The intent was to reduce repeated stack reads and traversal overhead without changing evaluation values or search behavior.

## Controlled measurement

The Apple Silicon CI workflow built the pinned official baseline commit and the candidate on the same runner, with matching compiler configuration, network files, architecture, and benchmark node count. It ran three `bench` repetitions per binary and compared median metrics.

| Metric | Official baseline | Candidate |
|---|---:|---:|
| Source commit | `84eda064` | `85ab7161` |
| Benchmark nodes | 2,447,458 | 2,447,458 |
| Median NPS | 858,455 | 851,882 |
| Median time | 2,851 ms | 2,873 ms |

The candidate measured 0.77% lower NPS, within expected benchmark noise. All comparability checks passed, including identical network hashes, compiler configuration, host model, architecture, and node counts.

A preceding single-run comparison appeared to show a large speedup, but the repeated controlled comparison did not reproduce it. The single-run result was therefore treated as measurement noise, not evidence. After the source change was reverted, a later comparison of the identical source also showed a 5.6% difference between three contiguous runs per binary. That demonstrated that this runner has meaningful time/order drift even when the binaries contain the same source.

The workflow therefore now performs warmups followed by seven alternating baseline/candidate bench pairs and uses the median pairwise NPS delta. A 3% band is treated as within measurement noise. This paired method is the required gate for future performance patches.

## Decision

Revert the source change and retain the original Stockfish accumulator implementation. No source-level performance improvement is claimed.

## Lesson

A profile hotspot is a place to investigate, not proof that a proposed rewrite will help. Keep source changes only when repeated same-machine measurements show a reproducible improvement and paired-game testing confirms no strength regression.
