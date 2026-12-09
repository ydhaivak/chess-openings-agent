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

def evaluate(fen: str, depth: int = 12, multipv: int = 1) -> dict:
    """Return Stockfish's evaluation of a position.

    When multipv == 1 (default) returns the same dict as before.
    When multipv > 1, also includes a 'candidates' list of dicts
    [{san, uci, score_cp, mate}, ...] for the top N moves.

    score_cp / mate are always from White's perspective.
    """
    board = chess.Board(fen)
    eng = get_engine()

    with _engine_lock:
        raw = eng.analyse(board, chess.engine.Limit(depth=depth), multipv=multipv)

    # multipv=1 → single dict; multipv>1 → list of dicts
    infos: list = raw if isinstance(raw, list) else [raw]
    if not infos:
        return {"score_cp": None, "mate": None,
                "best_move_san": "", "best_move_uci": "", "pv_sans": []}

    # Main line is infos[0]
    info = infos[0]
    score = info["score"].white()
    if score.is_mate():
        score_cp, mate = None, score.mate()
    else:
        score_cp, mate = score.score(), None

    pv = info.get("pv", [])
    best_move = pv[0] if pv else None
    best_move_san = board.san(best_move) if best_move else ""
    best_move_uci = best_move.uci() if best_move else ""

    pv_sans: list[str] = []
    pv_board = board.copy()
    for m in pv[:4]:
        try:
            pv_sans.append(pv_board.san(m))
            pv_board.push(m)
        except Exception:
            break

    result = {
        "score_cp": score_cp,
        "mate": mate,
        "best_move_san": best_move_san,
        "best_move_uci": best_move_uci,
        "pv_sans": pv_sans,
    }

    if multipv > 1:
        candidates: list[dict] = []
        for inf in infos:
            pv_i = inf.get("pv", [])
            m_i = pv_i[0] if pv_i else None
            if not m_i:
                continue
            s_i = inf["score"].white()
            candidates.append({
                "san":      board.san(m_i),
                "uci":      m_i.uci(),
                "score_cp": s_i.score() if not s_i.is_mate() else None,
                "mate":     s_i.mate()  if s_i.is_mate()     else None,
            })
        result["candidates"] = candidates

    return result
