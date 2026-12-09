"""Stockfish wrapper. Opens the engine once and reuses it across requests.

Thread-safe: a Lock guards every analyse() call so concurrent FastAPI
requests don't interleave UCI I/O with the same engine process.
Configure via env vars:
  STOCKFISH_PATH – explicit binary path
  (falls back to shutil.which then /usr/games/stockfish)
"""

import os
import shutil
import threading
from typing import Optional

import chess
import chess.engine

# ---------------------------------------------------------------------------
# Binary discovery
# ---------------------------------------------------------------------------

def _find_stockfish() -> str:
    path = os.environ.get("STOCKFISH_PATH")
    if path:
        return path
    found = shutil.which("stockfish")
    if found:
        return found
    return "/usr/games/stockfish"   # Debian apt location (Cloud Run)


# ---------------------------------------------------------------------------
# Engine lifecycle (one process, reused for the app's lifetime)
# ---------------------------------------------------------------------------

_engine: Optional[chess.engine.SimpleEngine] = None
_engine_lock = threading.Lock()   # guards analyse() — SimpleEngine is not thread-safe


def get_engine() -> chess.engine.SimpleEngine:
    global _engine
    if _engine is None:
        sf = chess.engine.SimpleEngine.popen_uci(_find_stockfish())
        sf.configure({"Threads": 1, "Hash": 64})
        _engine = sf
    return _engine


def close_engine() -> None:
    global _engine
    if _engine is not None:
        _engine.quit()
        _engine = None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def evaluate(fen: str, depth: int = 12) -> dict:
    """Return Stockfish's evaluation of a position.

    Returns:
        score_cp    – centipawns from White's perspective (None if forced mate)
        mate        – moves to mate (positive = White mates; None if not forced)
        best_move_san – best move in Standard Algebraic Notation
        best_move_uci – best move in UCI notation
        pv_sans     – first 4 half-moves of the principal variation as SAN list
    """
    board = chess.Board(fen)
    eng = get_engine()

    with _engine_lock:
        info = eng.analyse(board, chess.engine.Limit(depth=depth))

    score = info["score"].white()
    if score.is_mate():
        score_cp = None
        mate = score.mate()
    else:
        score_cp = score.score()
        mate = None

    pv = info.get("pv", [])
    best_move = pv[0] if pv else None
    best_move_san = board.san(best_move) if best_move else ""
    best_move_uci = best_move.uci() if best_move else ""

    # Convert principal variation to SAN (up to 4 half-moves)
    pv_sans: list[str] = []
    pv_board = board.copy()
    for m in pv[:4]:
        try:
            pv_sans.append(pv_board.san(m))
            pv_board.push(m)
        except Exception:
            break

    return {
        "score_cp": score_cp,
        "mate": mate,
        "best_move_san": best_move_san,
        "best_move_uci": best_move_uci,
        "pv_sans": pv_sans,
    }
