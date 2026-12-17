# Apple M1 Pro baseline record

**Status:** Previously measured on the user's M1 Pro development machine  
**Source revision:** `84eda064146c63fa3b75464ad423d6bffce4d659`  
**Reference binary:** `src/stockfish-baseline`  
**Build family:** Native Apple Silicon profile-guided optimized build (`ARCH=apple-silicon`)

## Recorded built-in benchmark

| Metric | Recorded value |
|---|---:|
| Nodes searched | 2,497,913 |
| Elapsed time | 1.756 s |
| Nodes per second | 1,422,501 |
| Search depth | 13 |

The reference binary was also exercised with Fastchess's UCI compliance checker.

## Interpretation

This is the preserved performance reference for the M1 Pro. It is not an Elo result and does not establish playing-strength superiority. Future candidates must be built with the same compiler settings, architecture, NNUE network, Threads, Hash, and time controls, then tested in paired self-play.

## Metadata still to attach

The earlier measurement did not leave a complete machine-readable capture in the repository. The new `research/capture_baseline.py` script records the engine binary SHA-256, source state, CPU/OS details, compiler output, UCI options, network hashes when available, and complete bench output. A fresh capture can add those details without replacing this historical measurement.
