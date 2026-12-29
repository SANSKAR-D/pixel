"""Tests and P8-02 eval for Tic-Tac-Toe engine and `games_agent`."""

from __future__ import annotations

import random
import unittest

from google.adk.agents import LlmAgent
from google.adk.tools.agent_tool import AgentTool

from pixel.agents import agent as agent_module
from pixel.agents.games import create_games_agent, create_games_tool
from pixel.config import AgentConfig, PixelConfig, load_config
from pixel.tools.games import (
    ConnectFourGame,
    RockPaperScissorsGame,
    TicTacToeGame,
    best_tic_tac_toe_move,
    create_game_tools,
)


class GamesAgentTests(unittest.TestCase):
    def test_tic_tac_toe_win_draw_and_illegal_move(self) -> None:
        g = TicTacToeGame()
        self.assertEqual(len(g.legal_moves()), 9)
        bad = g.step("9")
        self.assertFalse(bad["ok"])

        for mv in ("0", "3", "1", "4", "2"):
            res = g.step(mv)
            self.assertTrue(res["ok"])
        self.assertTrue(res["over"])
        self.assertEqual(res["winner"], "X")
        self.assertEqual(g.legal_moves(), [])

        draw_game = TicTacToeGame()
        for mv in ("0", "1", "2", "4", "3", "5", "7", "6", "8"):
            res = draw_game.step(mv)
            self.assertTrue(res["ok"])
        self.assertEqual(res["winner"], "draw")

    def test_game_tools_and_agent_wiring(self) -> None:
        game_start, game_state, game_legal_moves, _game_step, game_play_turn = create_game_tools()
        self.assertTrue(game_start("tic_tac_toe")["ok"])
        self.assertFalse(game_start("chess")["ok"])
        turn = game_play_turn("4")
        self.assertTrue(turn["ok"])
        self.assertIn("pixel_move", turn)
        self.assertEqual(len(game_legal_moves()["legal_moves"]), 7)
        self.assertEqual(game_state()["game"], "tic_tac_toe")

        cfg = PixelConfig(agent=AgentConfig(model="gemini-2.5-flash"))
        games = create_games_agent(config=cfg)
        self.assertIsInstance(games, LlmAgent)
        self.assertEqual(games.name, "games_agent")
        self.assertEqual(len(games.tools), 5)

        tool = create_games_tool(config=cfg)
        self.assertIsInstance(tool, AgentTool)
        self.assertEqual(tool.name, "games_agent")

        tool_names = [t.name for t in agent_module.root_agent.tools]
        self.assertIn("games_agent", tool_names)
        self.assertIn("games_agent", load_config().policy.tiers)

    def test_p8_02_legal_move_rate_and_beats_random_baseline(self) -> None:
        rng = random.Random(42)
        total_moves = 0
        legal_moves_count = 0
        wins = 0
        losses = 0

        for idx in range(100):
            g = TicTacToeGame()
            agent_mark = "X" if idx % 2 == 0 else "O"
            while g.winner is None:
                legal = g.legal_moves()
                if g.turn == agent_mark:
                    mv = best_tic_tac_toe_move(g.board, agent_mark)
                    total_moves += 1
                    if mv in legal:
                        legal_moves_count += 1
                else:
                    mv = rng.choice(legal)
                res = g.step(mv)
                self.assertTrue(res["ok"])
            if g.winner == agent_mark:
                wins += 1
            elif g.winner != "draw":
                losses += 1

        legal_rate = legal_moves_count / total_moves
        self.assertGreaterEqual(legal_rate, 0.99)
        self.assertEqual(losses, 0)
        self.assertGreater(wins, 50)

    def test_connect_four_and_rps_engines(self) -> None:
        c4 = ConnectFourGame()
        self.assertEqual(len(c4.legal_moves()), 7)
        for mv in ("0", "1", "0", "1", "0", "1", "0"):
            res = c4.step(mv)
            self.assertTrue(res["ok"])
        self.assertEqual(res["winner"], "X")

        rps = RockPaperScissorsGame()
        r = rps.step("rock")
        self.assertTrue(r["ok"])
        self.assertIn(r["winner"], ("X", "O", "draw"))
        self.assertFalse(rps.step("lizard")["ok"])


if __name__ == "__main__":
    unittest.main()
