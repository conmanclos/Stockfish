# M1 Pro Build and Baseline

This guide is for building the current Stockfish source natively on an Apple M1 Pro.

## 1. Confirm the machine

```bash
system_profiler SPHardwareDataType | grep -E "Chip|Processor Name|Total Number of Cores"
sysctl -n hw.ncpu
```

M1 Pro systems exist with different CPU-core configurations. Use the detected count; do not assume every M1 Pro has the same core count.

## 2. Install build tools

```bash
xcode-select --install
```

If Homebrew is installed, ensure the standard build tools are available:

```bash
brew install make
```

The Apple-provided `make` is also sufficient for the normal build.

## 3. Build the optimized M1 Pro engine

From the repository root:

```bash
cd src
make clean
make -j"$(sysctl -n hw.ncpu)" profile-build ARCH=apple-silicon
```

The `apple-silicon` architecture enables the ARM64/NEON path and ARM dot-product support. `profile-build` performs Stockfish's profile-guided build process; it is the recommended first performance build, not a chess-strength modification.

## 4. Verify the binary

```bash
file ./stockfish
./stockfish compiler
./stockfish
```

At the UCI prompt, enter:

```text
uci
isready
quit
```

Confirm the engine starts, reports its options, and reaches `readyok`.

## 5. Record a reproducible baseline

Run the built-in benchmark and save its complete output:

```bash
./stockfish bench 2>&1 | tee m1-pro-baseline-bench.txt
```

Record the exact source commit, compiler version, macOS version, CPU-core count, benchmark nodes/time/NPS, and whether the machine was on battery or power. Keep background workloads low and use the same conditions for every comparison.

## 6. Strength testing rules

A candidate is not stronger merely because it reports higher NPS or finishes the built-in benchmark faster. For every search/evaluation change:

1. Keep an unchanged reference binary from the same source revision and network.
2. Run paired self-play games with colors reversed and identical time controls, hash, threads, and opening positions.
3. Use enough games and a sequential statistical test (SPRT/Fishtest-style) to distinguish a real Elo gain from noise.
4. Reject changes that do not demonstrate a statistically credible improvement or that introduce correctness/perft/UCI regressions.

## Important

This build guide does not claim that the engine is stronger than official Stockfish. It establishes a properly optimized M1 Pro binary and a repeatable baseline before we experiment with search or NNUE changes.
