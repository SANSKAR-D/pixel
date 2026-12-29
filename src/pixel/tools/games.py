"""Turn-based game interface and engines (Tic Tac Toe, Connect Four, RPS) for `games_agent`."""

from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any, Protocol

_WIN_LINES: tuple[tuple[int, int, int], ...] = (
    (0, 1, 2),
    (3, 4, 5),
    (6, 7, 8),
    (0, 3, 6),
    (1, 4, 7),
    (2, 5, 8),
    (0, 4, 8),
    (2, 4, 6),
)


class TurnBasedGame(Protocol):
    """Minimal turn-based game interface (`state`, `legal_moves`, `step`)."""

    def state(self) -> dict[str, Any]: ...
    def legal_moves(self) -> list[str]: ...
    def step(self, move: str) -> dict[str, Any]: ...


def _check_winner_line(board: list[str]) -> tuple[str | None, list[int]]:
    for a, b, c in _WIN_LINES:
        if board[a] != " " and board[a] == board[b] == board[c]:
            return board[a], [a, b, c]
    if " " not in board:
        return "draw", []
    return None, []


def _check_winner(board: list[str]) -> str | None:
    return _check_winner_line(board)[0]


def _render_board(board: list[str]) -> str:
    cells = [board[i] if board[i] != " " else str(i) for i in range(9)]
    rows = [f" {cells[r]} | {cells[r + 1]} | {cells[r + 2]} " for r in (0, 3, 6)]
    return "\n---+---+---\n".join(rows)


class TicTacToeGame:
    """3x3 Tic Tac Toe with moves `'0'`..`'8'` (row-major)."""

    def __init__(self) -> None:
        self.board: list[str] = [" "] * 9
        self.turn: str = "X"
        self.winner: str | None = None

    def legal_moves(self) -> list[str]:
        if self.winner is not None:
            return []
        return [str(i) for i, cell in enumerate(self.board) if cell == " "]

    def state(self) -> dict[str, Any]:
        _, win_cells = _check_winner_line(self.board)
        return {
            "ok": True,
            "game": "tic_tac_toe",
            "board": list(self.board),
            "display": _render_board(self.board),
            "turn": self.turn,
            "winner": self.winner,
            "winning_cells": win_cells,
            "over": self.winner is not None,
            "legal_moves": self.legal_moves(),
        }

    def step(self, move: str) -> dict[str, Any]:
        m = str(move).strip()
        if m not in self.legal_moves():
            return {
                "ok": False,
                "error": f"Illegal move {move!r}. Legal moves: {self.legal_moves()}",
                **{k: v for k, v in self.state().items() if k != "ok"},
            }
        self.board[int(m)] = self.turn
        self.winner = _check_winner(self.board)
        if self.winner is None:
            self.turn = "O" if self.turn == "X" else "X"
        return self.state()

    def auto_reply(self) -> dict[str, Any]:
        mv = best_tic_tac_toe_move(self.board, self.turn)
        return {**self.step(mv), "pixel_move": mv}


def best_tic_tac_toe_move(board: list[str], player: str) -> str:
    """Return an optimal legal move (`'0'`..`'8'`) for `player` using minimax."""
    other = "O" if player == "X" else "X"

    def _minimax(b: list[str], cur: str, depth: int) -> tuple[int, int]:
        win = _check_winner(b)
        if win == player:
            return 10 - depth, -1
        if win == other:
            return depth - 10, -1
        if win == "draw":
            return 0, -1
        best_score = -100 if cur == player else 100
        best_idx = -1
        nxt = other if cur == player else player
        for i in range(9):
            if b[i] != " ":
                continue
            b[i] = cur
            score, _ = _minimax(b, nxt, depth + 1)
            b[i] = " "
            if (cur == player and score > best_score) or (cur != player and score < best_score):
                best_score, best_idx = score, i
        return best_score, best_idx

    _, idx = _minimax(list(board), player, 0)
    return str(idx)


_C4_ROWS, _C4_COLS = 6, 7


def _c4_winner_line(grid: list[list[str]]) -> tuple[str | None, list[int]]:
    for r in range(_C4_ROWS):
        for c in range(_C4_COLS):
            p = grid[r][c]
            if p == " ":
                continue
            for dr, dc in ((0, 1), (1, 0), (1, 1), (1, -1)):
                if all(
                    0 <= r + k * dr < _C4_ROWS
                    and 0 <= c + k * dc < _C4_COLS
                    and grid[r + k * dr][c + k * dc] == p
                    for k in range(1, 4)
                ):
                    return p, [(r + k * dr) * _C4_COLS + (c + k * dc) for k in range(4)]
    if all(grid[0][c] != " " for c in range(_C4_COLS)):
        return "draw", []
    return None, []


def _c4_winner(grid: list[list[str]]) -> str | None:
    return _c4_winner_line(grid)[0]


class ConnectFourGame:
    """6x7 Connect Four with column moves `'0'`..`'6'`."""

    def __init__(self) -> None:
        self.grid: list[list[str]] = [[" "] * _C4_COLS for _ in range(_C4_ROWS)]
        self.turn: str = "X"
        self.winner: str | None = None

    def legal_moves(self) -> list[str]:
        if self.winner is not None:
            return []
        return [str(c) for c in range(_C4_COLS) if self.grid[0][c] == " "]

    def state(self) -> dict[str, Any]:
        _, win_cells = _c4_winner_line(self.grid)
        return {
            "ok": True,
            "game": "connect_four",
            "board": [cell for row in self.grid for cell in row],
            "rows": _C4_ROWS,
            "cols": _C4_COLS,
            "display": "\n".join("|" + "|".join(row) + "|" for row in self.grid),
            "turn": self.turn,
            "winner": self.winner,
            "winning_cells": win_cells,
            "over": self.winner is not None,
            "legal_moves": self.legal_moves(),
        }

    def step(self, move: str) -> dict[str, Any]:
        m = str(move).strip()
        if m not in self.legal_moves():
            return {
                "ok": False,
                "error": f"Illegal move {move!r}. Legal moves: {self.legal_moves()}",
                **{k: v for k, v in self.state().items() if k != "ok"},
            }
        col = int(m)
        for r in range(_C4_ROWS - 1, -1, -1):
            if self.grid[r][col] == " ":
                self.grid[r][col] = self.turn
                break
        self.winner = _c4_winner(self.grid)
        if self.winner is None:
            self.turn = "O" if self.turn == "X" else "X"
        return self.state()

    def auto_reply(self) -> dict[str, Any]:
        mv = best_connect_four_move(self.grid, self.turn)
        return {**self.step(mv), "pixel_move": mv}


def best_connect_four_move(grid: list[list[str]], player: str) -> str:
    """Pick a strong Connect Four column (`'0'`..`'6'`): win, block, or center-biased."""
    other = "O" if player == "X" else "X"
    cols = [c for c in (3, 2, 4, 1, 5, 0, 6) if grid[0][c] == " "]

    def _drop(c: int, mark: str) -> int:
        for r in range(_C4_ROWS - 1, -1, -1):
            if grid[r][c] == " ":
                grid[r][c] = mark
                return r
        return -1

    for target in (player, other):
        for c in cols:
            r = _drop(c, target)
            won = _c4_winner(grid) == target
            grid[r][c] = " "
            if won:
                return str(c)
    return str(cols[0])


_RPS_BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}


class RockPaperScissorsGame:
    """Round-by-round Rock Paper Scissors (`'rock'`, `'paper'`, `'scissors'`)."""

    def __init__(self) -> None:
        self.last_user: str | None = None
        self.last_pixel: str | None = None
        self.winner: str | None = None
        self.rounds: int = 0

    def legal_moves(self) -> list[str]:
        return ["rock", "paper", "scissors"]

    def state(self) -> dict[str, Any]:
        return {
            "ok": True,
            "game": "rps",
            "last_user": self.last_user,
            "last_pixel": self.last_pixel,
            "winner": self.winner,
            "rounds": self.rounds,
            "over": False,
            "legal_moves": self.legal_moves(),
        }

    def step(self, move: str) -> dict[str, Any]:
        m = str(move).strip().lower()
        if m not in _RPS_BEATS:
            return {
                "ok": False,
                "error": f"Illegal move {move!r}. Choose rock, paper, or scissors.",
            }
        pixel = random.choice(self.legal_moves())
        self.last_user = m
        self.last_pixel = pixel
        self.rounds += 1
        if m == pixel:
            self.winner = "draw"
        elif _RPS_BEATS[m] == pixel:
            self.winner = "X"
        else:
            self.winner = "O"
        return {**self.state(), "pixel_move": pixel}

    def auto_reply(self) -> dict[str, Any]:
        return self.state()


GAME_ALIASES: dict[str, str] = {
    "tic_tac_toe": "tictactoe",
    "tictactoe": "tictactoe",
    "tic-tac-toe": "tictactoe",
    "connect_four": "connect4",
    "connect4": "connect4",
    "connect-four": "connect4",
    "rps": "rps",
    "rock_paper_scissors": "rps",
}


def make_game(name: str) -> TicTacToeGame | ConnectFourGame | RockPaperScissorsGame:
    """Instantiate a supported turn-based game by canonical or alias name."""
    key = GAME_ALIASES.get(name.strip().lower())
    if key == "tictactoe":
        return TicTacToeGame()
    if key == "connect4":
        return ConnectFourGame()
    if key == "rps":
        return RockPaperScissorsGame()
    raise ValueError(f"Unsupported game: {name!r}")


def create_game_tools() -> tuple[
    Callable[..., dict[str, Any]],
    Callable[..., dict[str, Any]],
    Callable[..., dict[str, Any]],
    Callable[..., dict[str, Any]],
    Callable[..., dict[str, Any]],
]:
    """Create stateful per-agent game tools."""
    games: dict[str, Any] = {"default": TicTacToeGame()}

    def game_start(game: str = "tic_tac_toe") -> dict[str, Any]:
        """Start or reset a game (`tic_tac_toe`, `connect_four`, or `rps`)."""
        try:
            games["default"] = make_game(game)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        return games["default"].state()

    def game_state() -> dict[str, Any]:
        """Return the current board, turn, winner, and legal moves."""
        return games["default"].state()

    def game_legal_moves() -> dict[str, Any]:
        """Return the list of legal moves for the current game state."""
        g = games["default"]
        return {
            "ok": True,
            "turn": getattr(g, "turn", "X"),
            "legal_moves": g.legal_moves(),
            "over": bool(g.state().get("over")),
        }

    def game_step(move: str) -> dict[str, Any]:
        """Apply a single move for the current player."""
        return games["default"].step(move)

    def game_play_turn(user_move: str) -> dict[str, Any]:
        """Apply the user's move and automatically play Pixel's reply."""
        g = games["default"]
        res = g.step(user_move)
        if not res["ok"] or res.get("over") or isinstance(g, RockPaperScissorsGame):
            return res
        return g.auto_reply()

    return (game_start, game_state, game_legal_moves, game_step, game_play_turn)
