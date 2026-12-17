import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import chess

from research.capture_baseline import parse_bench_metrics, parse_uci_identity
from research.make_opening_book import generate_epd
from research.run_strength_test import build_command
from research.run_suite import load_epd_positions, summarize_positions
from research.verify_candidate_union import collect_candidates, summarize as summarize_candidate_union
from research.compare_baselines import compare as compare_baselines, paired_benchmark
from research.capture_baseline import parse_macos_hardware_summary
from research.portfolio_engine import allocate_time_ms, parse_go, parse_position
from research.engine_lab import (EngineError, EngineResult, aggregate, parse_engine,
                                  UciProcess, diversity_summary, parse_engine_option, parse_info_lines, validate_result)


class ResearchHarnessTests(unittest.TestCase):
    def test_aggregation_uses_ranks_not_incompatible_scores(self):
        engines = [
            EngineResult("alpha", "/alpha", 100, "e2e4", None, [
                {"rank": 1, "depth": 20, "score_type": "cp", "score": 120, "pv": ["e2e4"]},
                {"rank": 2, "depth": 20, "score_type": "cp", "score": 80, "pv": ["d2d4"]},
            ]),
            EngineResult("beta", "/beta", 100, "d2d4", None, [
                {"rank": 1, "depth": 20, "score_type": "mate", "score": 3, "pv": ["d2d4"]},
                {"rank": 2, "depth": 20, "score_type": "cp", "score": -900, "pv": ["e2e4"]},
            ]),
        ]
        ranking = aggregate(engines)
        self.assertEqual(ranking[0]["rank_points"], ranking[1]["rank_points"])
        self.assertEqual(ranking[0]["first_place_votes"], 1)
        self.assertEqual(ranking[1]["first_place_votes"], 1)
        self.assertEqual({row["move"] for row in ranking}, {"e2e4", "d2d4"})

    def test_legal_bestmove_and_pv_pass(self):
        board = chess.Board()
        result = EngineResult("test", "/test", 1, "e2e4", None, [
            {"rank": 1, "depth": 1, "score_type": "cp", "score": 0,
             "pv": ["e2e4", "e7e5", "g1f3"]},
        ])
        validate_result(result, board)

    def test_illegal_bestmove_fails(self):
        with self.assertRaises(EngineError):
            validate_result(EngineResult("test", "/test", 1, "e2e5", None, []), chess.Board())

    def test_illegal_pv_fails(self):
        result = EngineResult("test", "/test", 1, "e2e4", None, [
            {"rank": 1, "depth": 1, "score_type": "cp", "score": 0,
             "pv": ["e2e4", "e7e4"]},
        ])
        with self.assertRaises(EngineError):
            validate_result(result, chess.Board(), {"e2e4", "d2d4"})

    def test_terminal_position_accepts_no_move(self):
        board = chess.Board("7k/5Q2/6K1/8/8/8/8/8 b - - 0 1")
        self.assertFalse(any(board.legal_moves))
        validate_result(EngineResult("test", "/test", 1, "(none)", None, []), board)

    def test_info_parser_keeps_deepest_complete_record_per_rank(self):
        lines = [
            "info depth 12 multipv 1 score cp 18 nodes 1000 nps 50000 wdl 300 400 300 pv e2e4 e7e5",
            "info depth 10 multipv 2 score cp 12 pv d2d4 d7d5",
            "info depth 14 multipv 1 score cp 25 nodes 2000 nps 60000 wdl 400 300 300 pv d2d4 d7d5",
            "info depth 13 multipv 1 score cp 20 pv c2c4",
        ]
        parsed = parse_info_lines(lines)
        self.assertEqual([row["rank"] for row in parsed], [1, 2])
        self.assertEqual(parsed[0]["depth"], 14)
        self.assertEqual(parsed[0]["pv"], ["d2d4", "d7d5"])
        self.assertEqual(parsed[0]["nodes"], 2000)
        self.assertEqual(parsed[0]["wdl"], [400, 300, 300])
        self.assertIsNone(parsed[1]["nodes"])

    def test_info_parser_ignores_incomplete_and_non_info_lines(self):
        parsed = parse_info_lines([
            "id name FakeEngine",
            "info depth 20 score cp 40 nodes 500",
            "info string searching",
        ])
        self.assertEqual(parsed, [])

    def test_fake_uci_engine_completes_handshake_and_analysis(self):
        source = f"""#!{sys.executable}
import sys
for raw in sys.stdin:
    command = raw.strip()
    if command == "uci":
        print("id name TestEngine", flush=True)
        print("id author ResearchHarness", flush=True)
        print("option name Threads type spin default 1 min 1 max 8", flush=True)
        print("option name Hash type spin default 16 min 1 max 1024", flush=True)
        print("option name MultiPV type spin default 1 min 1 max 8", flush=True)
        print("option name UCI_ShowWDL type check default false", flush=True)
        print("option name Backend type combo default cpu var cpu var metal", flush=True)
        print("uciok", flush=True)
    elif command == "isready":
        print("readyok", flush=True)
    elif command.startswith("go "):
        if "searchmoves" in command:
            assert command.split()[1:4] == ["movetime", "25", "searchmoves"]
        print("info depth 8 multipv 1 score cp 22 nodes 500 pv e2e4 e7e5", flush=True)
        print("bestmove e2e4 ponder e7e5", flush=True)
    elif command == "quit":
        break
"""
        with tempfile.TemporaryDirectory() as directory:
            executable = os.path.join(directory, "fake_uci.py")
            with open(executable, "w", encoding="utf-8") as handle:
                handle.write(source)
            os.chmod(executable, 0o755)
            with UciProcess("fake", executable, timeout=2) as engine:
                result = engine.analyze(chess.STARTING_FEN, 1, 25, 1, 16, {"Backend": "metal"}, ["e2e4", "d2d4"])
                cancelled = threading.Event()
                cancelled.set()
                with self.assertRaises(EngineError):
                    engine.analyze(chess.STARTING_FEN, 1, 25, 1, 16,
                                   {"Backend": "metal"}, ["e2e4"], new_game=False,
                                   stop_event=cancelled)
                self.assertEqual(engine.identity["name"], "TestEngine")
                self.assertEqual(engine.identity["author"], "ResearchHarness")
                self.assertEqual(engine.configured_options["Threads"], "1")
                self.assertEqual(engine.configured_options["Hash"], "16")
                self.assertEqual(engine.configured_options["MultiPV"], "1")
                self.assertEqual(engine.configured_options["UCI_ShowWDL"], "true")
                self.assertEqual(engine.configured_options["Backend"], "metal")
            validate_result(result, chess.Board())
            self.assertEqual(result.bestmove, "e2e4")
            self.assertEqual(result.ponder, "e7e5")
            self.assertEqual(result.lines[0]["nodes"], 500)
            self.assertIn("Threads", result.uci_options)
            self.assertEqual(result.configured_options["UCI_ShowWDL"], "true")


    def test_baseline_parser_extracts_bench_metrics(self):
        metrics = parse_bench_metrics(
            "Total time (ms) : 1234\nNodes searched  : 567890\nNodes/second    : 460000"
        )
        self.assertEqual(metrics, {
            "total_time_ms": 1234,
            "nodes": 567890,
            "nodes_per_second": 460000,
        })

    def test_baseline_parser_extracts_engine_identity_and_networks(self):
        identity, networks = parse_uci_identity(
            "id name Stockfish Test\n"
            "id author Stockfish developers\n"
            "option name EvalFile type string default nn-123456789abc.nnue\n"
            "option name EvalFileSmall type string default nn-abcdef123456.nnue\n"
        )
        self.assertEqual(identity["name"], "Stockfish Test")
        self.assertEqual(identity["author"], "Stockfish developers")
        self.assertEqual(networks["EvalFile"], "nn-123456789abc.nnue")
        self.assertEqual(networks["EvalFileSmall"], "nn-abcdef123456.nnue")


    def test_opening_book_generator_validates_san_and_writes_epd(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "openings.txt"
            source.write_text("Test Ruy|e4 e5 Nf3 Nc6 Bb5 a6\n", encoding="utf-8")
            records = generate_epd(source)
        self.assertEqual(len(records), 1)
        self.assertIn('id "Test Ruy";', records[0])
        self.assertIn(" w ", records[0])

    def test_opening_book_generator_rejects_illegal_san(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "bad-openings.txt"
            source.write_text("Bad line|e4 e5 Qh9\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                generate_epd(source)

    def test_fastchess_command_is_paired_and_uses_sprt(self):
        from argparse import Namespace
        args = Namespace(
            fastchess=Path("/tools/fastchess"),
            baseline=Path("/engines/baseline"),
            candidate=Path("/engines/candidate"),
            openings=Path("/books/openings.epd"),
            tc="10+0.1", threads=1, hash_mb=256, rounds=100000,
            concurrency=1, seed=20261216, max_moves=400,
            no_sprt=False, elo0=0.0, elo1=2.0, alpha=0.05, beta=0.05,
        )
        command = build_command(args, Path("/results/games.pgn"), Path("/results/run.log"))
        self.assertEqual(command.count("-engine"), 2)
        self.assertIn("-repeat", command)
        self.assertIn("-sprt", command)
        self.assertIn("option.Threads=1", command)
        self.assertIn("option.Hash=256", command)
        self.assertIn("format=epd", command)
        self.assertIn("model=normalized", command)


    def test_candidate_diversity_reports_overlap_without_mixing_scores(self):
        engines = [
            EngineResult("alpha", "/alpha", 10, "e2e4", None, [
                {"rank": 1, "depth": 10, "score_type": "cp", "score": 100, "pv": ["e2e4"]},
                {"rank": 2, "depth": 10, "score_type": "cp", "score": 50, "pv": ["d2d4"]},
            ]),
            EngineResult("beta", "/beta", 10, "d2d4", None, [
                {"rank": 1, "depth": 10, "score_type": "mate", "score": 4, "pv": ["d2d4"]},
                {"rank": 2, "depth": 10, "score_type": "cp", "score": -700, "pv": ["c2c4"]},
            ]),
        ]
        summary = diversity_summary(engines)
        self.assertEqual(summary["candidate_union_size"], 3)
        self.assertFalse(summary["all_bestmoves_agree"])
        self.assertEqual(summary["pairwise"][0]["shared_candidates"], 1)
        self.assertAlmostEqual(summary["pairwise"][0]["jaccard_overlap"], 1 / 3)
        self.assertTrue(summary["pairwise"][0]["bestmove_agreement"] is False)


    def test_epd_suite_loader_preserves_position_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "suite.epd"
            path.write_text(
                'rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - id "Opening A";\n',
                encoding="utf-8",
            )
            positions = load_epd_positions(path)
        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0]["id"], "Opening A")
        self.assertEqual(positions[0]["fen"], chess.STARTING_FEN)

    def test_suite_summary_aggregates_disagreement_and_overlap(self):
        positions = [
            {"analysis": {"candidate_diversity": {
                "all_bestmoves_agree": False,
                "candidate_union_size": 3,
                "pairwise": [{"jaccard_overlap": 1 / 3}],
            }}},
            {"analysis": {"candidate_diversity": {
                "all_bestmoves_agree": True,
                "candidate_union_size": 2,
                "pairwise": [{"jaccard_overlap": 1.0}],
            }}},
        ]
        summary = summarize_positions(positions, 2)
        self.assertEqual(summary["position_count"], 2)
        self.assertEqual(summary["bestmove_agreement_rate"], 0.5)
        self.assertEqual(summary["mean_candidate_union_size"], 2.5)
        self.assertAlmostEqual(summary["mean_pairwise_jaccard_overlap"], 2 / 3)


    def test_engine_option_parser_preserves_values(self):
        self.assertEqual(parse_engine_option("lc0:Backend=metal"), ("lc0", "Backend", "metal"))
        self.assertEqual(parse_engine_option("stockfish:EvalFile=/tmp/network.nnue"),
                         ("stockfish", "EvalFile", "/tmp/network.nnue"))
        with self.assertRaises(Exception):
            parse_engine_option("missing-separators")

    def test_validation_rejects_bestmove_outside_searchmoves(self):
        result = EngineResult("test", "/test", 1, "g1f3", None, [
            {"rank": 1, "depth": 1, "score_type": "cp", "score": 0, "pv": ["g1f3"]},
        ])
        with self.assertRaises(EngineError):
            validate_result(result, chess.Board(), {"e2e4", "d2d4"})


    def test_candidate_union_collects_legal_roots_and_sources(self):
        analysis = {"engines": [
            {"name": "stockfish", "lines": [
                {"rank": 1, "pv": ["e2e4", "e7e5"]},
                {"rank": 2, "pv": ["d2d4", "d7d5"]},
            ]},
            {"name": "lc0", "lines": [
                {"rank": 1, "pv": ["d2d4", "d7d5"]},
                {"rank": 2, "pv": ["c2c4", "e7e5"]},
            ]},
        ]}
        union, reference, sources = collect_candidates(analysis, "stockfish", 2, chess.Board())
        self.assertEqual(union, ["c2c4", "d2d4", "e2e4"])
        self.assertEqual(reference, {"e2e4", "d2d4"})
        self.assertEqual(sources["d2d4"], ["lc0", "stockfish"])

    def test_candidate_union_summary_handles_skipped_positions(self):
        summary = summarize_candidate_union([
            {"skipped": "terminal", "candidate_union": [], "new_candidates": []},
            {
                "candidate_union": ["e2e4", "d2d4"],
                "new_candidates": ["d2d4"],
                "judge_selected_new_candidate": True,
                "judge_bestmove": "d2d4",
                "reference_bestmove": "e2e4",
            },
        ])
        self.assertEqual(summary["position_count"], 2)
        self.assertEqual(summary["analyzed_position_count"], 1)
        self.assertEqual(summary["skipped_position_count"], 1)
        self.assertEqual(summary["judge_selected_new_candidate_count"], 1)


    def test_benchmark_comparison_requires_matching_workload(self):
        base = {
            "source": {"commit": "baseline"},
            "host": {"system": "Darwin", "release": "15.0", "cpu": {"machine": "arm64"}},
            "engine": {
                "sha256": "base",
                "compiler": {"returncode": 0, "output": "Compilation architecture : ARM64\nCompilation settings : 64bit NEON"},
                "uci_exit_code": 0,
                "supported_networks": {"EvalFile": {"sha256": "network"}},
            },
            "bench": {"returncode": 0, "metrics": {
                "nodes": 1000, "total_time_ms": 1000, "nodes_per_second": 1000,
            }},
        }
        candidate = json.loads(json.dumps(base))
        candidate["source"]["commit"] = "candidate"
        candidate["engine"]["sha256"] = "candidate"
        candidate["bench"]["metrics"]["total_time_ms"] = 900
        candidate["bench"]["metrics"]["nodes_per_second"] = 1111
        result = compare_baselines(base, candidate)
        self.assertTrue(result["comparable"])
        self.assertEqual(result["change"]["verdict"], "faster")
        self.assertAlmostEqual(result["change"]["nps_percent"], 11.1, places=1)

    def test_benchmark_comparison_rejects_different_network_or_node_count(self):
        base = {
            "source": {"commit": "baseline"},
            "host": {"system": "Linux", "release": "1", "cpu": {"machine": "x86_64"}},
            "engine": {
                "sha256": "base",
                "compiler": {"returncode": 0, "output": "Compilation architecture : x86-64"},
                "uci_exit_code": 0,
                "supported_networks": {"EvalFile": {"sha256": "network-a"}},
            },
            "bench": {"returncode": 0, "metrics": {
                "nodes": 1000, "total_time_ms": 1000, "nodes_per_second": 1000,
            }},
        }
        candidate = json.loads(json.dumps(base))
        candidate["engine"]["supported_networks"]["EvalFile"]["sha256"] = "network-b"
        candidate["bench"]["metrics"]["nodes"] = 1001
        result = compare_baselines(base, candidate)
        self.assertFalse(result["comparable"])
        self.assertFalse(result["checks"]["same_network_hashes"])
        self.assertFalse(result["checks"]["same_bench_node_count"])


    def test_macos_hardware_summary_excludes_serials_and_uuids(self):
        raw = """Model Name: MacBook Pro
Model Identifier: MacBookPro18,3
Chip: Apple M1 Pro
Total Number of Cores: 10
Memory: 16 GB
Serial Number (system): PRIVATE-SERIAL
Hardware UUID: PRIVATE-UUID
"""
        summary = parse_macos_hardware_summary(raw)
        self.assertEqual(summary["Chip"], "Apple M1 Pro")
        self.assertEqual(summary["Memory"], "16 GB")
        self.assertNotIn("Serial Number (system)", summary)
        self.assertNotIn("Hardware UUID", summary)
        self.assertNotIn("PRIVATE-SERIAL", str(summary))
        self.assertNotIn("PRIVATE-UUID", str(summary))


    def test_portfolio_position_parser_supports_startpos_and_fen(self):
        board = parse_position("position startpos moves e2e4 e7e5 g1f3")
        self.assertEqual(board.ply(), 3)
        fen_board = parse_position("position fen " + chess.STARTING_FEN)
        self.assertEqual(fen_board.fen(), chess.STARTING_FEN)

    def test_portfolio_go_parser_extracts_clock_and_searchmoves(self):
        values, searchmoves, flags = parse_go("go movetime 1000 searchmoves e2e4 d2d4")
        self.assertEqual(values, {"movetime": 1000})
        self.assertEqual(searchmoves, ["e2e4", "d2d4"])
        self.assertEqual(flags, set())
        clock_values, clock_moves, _ = parse_go(
            "go wtime 10000 btime 9000 winc 100 binc 100"
        )
        self.assertEqual(clock_values["wtime"], 10000)
        self.assertIsNone(clock_moves)
        with self.assertRaises(ValueError):
            parse_go("go movetime 1000 searchmoves")

    def test_portfolio_time_allocation_respects_candidate_share(self):
        generation, judge = allocate_time_ms(
            {"movetime": 1000}, set(), chess.Board(), 500, 60
        )
        self.assertEqual(generation, 600)
        self.assertEqual(judge, 400)
        clock_generation, clock_judge = allocate_time_ms(
            {"wtime": 10000, "btime": 10000, "winc": 100, "binc": 100},
            set(), chess.Board(), 500, 60
        )
        self.assertGreater(clock_generation, 0)
        self.assertGreater(clock_judge, 0)
        self.assertAlmostEqual(clock_generation / (clock_generation + clock_judge), 0.60, delta=0.02)


    def test_paired_benchmark_alternates_engines_and_checks_nodes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake = (
                "#!/bin/sh\n"
                "echo 'Total time (ms) : 1000'\n"
                "echo 'Nodes searched : 1000'\n"
                "echo 'Nodes/second : 1000'\n"
            )
            baseline = root / "baseline-engine"
            candidate = root / "candidate-engine"
            baseline.write_text(fake, encoding="utf-8")
            candidate.write_text(fake, encoding="utf-8")
            baseline.chmod(0o755)
            candidate.chmod(0o755)
            result = paired_benchmark(str(baseline), str(candidate), 2, 5)
            self.assertTrue(result["successful"])
            self.assertTrue(result["all_nodes_equal"])
            self.assertEqual(result["runs_per_engine"], 2)
            self.assertEqual(result["median_paired_nps_change_percent"], 0)

    def test_engine_spec_requires_name_and_path(self):
        self.assertEqual(parse_engine("sf=/tmp/sf"), ("sf", "/tmp/sf"))
        with self.assertRaises(Exception):
            parse_engine("missing-separator")


if __name__ == "__main__":
    unittest.main()
