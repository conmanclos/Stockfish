import unittest

import chess

from research.engine_lab import (EngineError, EngineResult, aggregate, parse_engine,
                                  parse_info_lines, validate_result)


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
            validate_result(result, chess.Board())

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
    def test_engine_spec_requires_name_and_path(self):
        self.assertEqual(parse_engine("sf=/tmp/sf"), ("sf", "/tmp/sf"))
        with self.assertRaises(Exception):
            parse_engine("missing-separator")


if __name__ == "__main__":
    unittest.main()
