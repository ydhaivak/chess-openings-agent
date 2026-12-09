"""Opening book: loads data/opening_tree.json and data/opening_names.json at startup.

Public API
----------
lookup(fen)                 -> {in_book, name, eco, moves: [...sorted by games]}
classify_move(fen, uci)     -> {classification, pct}
                               classification: "main_line" | "sideline" | "rare" | "out_of_book"
sparring_move(fen)          -> uci string | None
"""

import json
import random
from pathlib import Path
from typing import Optional

import chess

_DATA = Path(__file__).parent / "data"
_tree: dict = {}
_names: dict = {}
_loaded = False


def _ensure_loaded() -> None:
    global _tree, _names, _loaded
    if _loaded:
        return
    names_path = _DATA / "opening_names.json"
    tree_path = _DATA / "opening_tree.json"
    with open(names_path) as f:
        _names = json.load(f)
    # Tree may not exist yet (cache script still running); treat as empty book
    if tree_path.exists():
        with open(tree_path) as f:
            _tree = json.load(f)
    _loaded = True


def _epd(fen: str) -> str:
    """Normalize a FEN to its EPD key using python-chess.

    chess.js always writes the en passant square after a double pawn push even
    when no capture is legal (e.g. 'd3' after 1.d4).  python-chess board.epd()
    only sets the ep square when at least one enemy pawn can actually capture,
    matching the keys built by the cache script.  Using board.epd() here keeps
    the lookup in sync with the tree regardless of which client sent the FEN.
    """
    return chess.Board(fen).epd()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def lookup(fen: str) -> dict:
    """Return book data for a position, or in_book=False if not found."""
    _ensure_loaded()
    epd = _epd(fen)
    if epd not in _tree:
        return {"in_book": False, "name": None, "eco": None, "moves": []}

    node = _tree[epd]
    name_data = _names.get(epd, {})
    return {
        "in_book": True,
        "name": name_data.get("name") or node.get("opening_name"),
        "eco":  name_data.get("eco"),
        "moves": sorted(node["moves"], key=lambda m: m["games"], reverse=True),
    }


def classify_move(fen_before: str, move_uci: str) -> dict:
    """Classify a move played from fen_before.

    Returns {classification, pct} where classification is one of:
      "main_line"   – most-played move in the book
      "sideline"    – in book, >= 5 % of games
      "rare"        – in book, < 5 % of games
      "out_of_book" – position or move not in book
    """
    _ensure_loaded()
    epd = _epd(fen_before)
    if epd not in _tree:
        return {"classification": "out_of_book", "pct": 0.0}

    moves = _tree[epd]["moves"]
    move_data = next((m for m in moves if m["uci"] == move_uci), None)
    if move_data is None:
        return {"classification": "out_of_book", "pct": 0.0}

    best = max(moves, key=lambda m: m["games"])
    if move_data["uci"] == best["uci"]:
        cls = "main_line"
    elif move_data["pct"] >= 5.0:
        cls = "sideline"
    else:
        cls = "rare"

    return {"classification": cls, "pct": move_data["pct"]}


def sparring_move(fen: str) -> Optional[str]:
    """Pick a move weighted by game count. Returns UCI string or None if out of book."""
    _ensure_loaded()
    epd = _epd(fen)
    if epd not in _tree:
        return None

    moves = _tree[epd]["moves"]
    if not moves:
        return None

    total = sum(m["games"] for m in moves)
    if total == 0:
        return random.choice(moves)["uci"]

    r = random.uniform(0, total)
    cumulative = 0.0
    for m in moves:
        cumulative += m["games"]
        if r <= cumulative:
            return m["uci"]
    return moves[-1]["uci"]
