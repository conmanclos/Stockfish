import unittest

import chess

from research.engine_lab import EngineError, EngineResult, aggregate, parse_engine, validate_result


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

    def test_engine_spec_requires_name_and_path(self):
        self.assertEqual(parse_engine("sf=/tmp/sf"), ("sf", "/tmp/sf"))
        with self.assertRaises(Exception):
            parse_engine("missing-separator")


if __name__ == "__main__":
    unittest.main()
