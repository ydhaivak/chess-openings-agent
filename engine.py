"""Stockfish wrapper. Opens the engine once at import time and reuses it."""

import os
import shutil
from typing import Optional

import chess
import chess.engine

# --- Find the binary ---

def _find_stockfish() -> str:
    path = os.environ.get("STOCKFISH_PATH")
    if path:
        return path
    found = shutil.which("stockfish")
    if found:
        return found
    return "/usr/games/stockfish"  # Debian apt location (Cloud Run)


_engine: Optional[chess.engine.SimpleEngine] = None


def get_engine() -> chess.engine.SimpleEngine:
    global _engine
    if _engine is None:
        _engine = chess.engine.SimpleEngine.popen_uci(_find_stockfish())
    return _engine


def close_engine() -> None:
    global _engine
    if _engine is not None:
        _engine.quit()
        _engine = None


# --- Public API ---

def evaluate(fen: str, depth: int = 12) -> dict:
    """Return Stockfish's evaluation of a position.

    Returns {"score_cp": int | None, "mate": int | None, "best_move_san": str}
    score_cp is from White's perspective (positive = White better).
    mate is moves-to-mate (positive = White mates, negative = Black mates).
    best_move_san is the best move in Standard Algebraic Notation.
    """
    board = chess.Board(fen)
    engine = get_engine()

    info = engine.analyse(board, chess.engine.Limit(depth=depth))

    score = info["score"].white()
    if score.is_mate():
        score_cp = None
        mate = score.mate()
    else:
        score_cp = score.score()
        mate = None

    best_move = info.get("pv", [None])[0]
    best_move_san = board.san(best_move) if best_move else ""

    return {"score_cp": score_cp, "mate": mate, "best_move_san": best_move_san}
