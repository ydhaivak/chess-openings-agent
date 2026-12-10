"""
/analyze pipeline — four clearly named stages so each class concept is easy to point to.

Stage 1  gather_facts()     – deterministic (python-chess + Stockfish + opening book)
Stage 2  coach_draft()      – Gemini, STRUCTURED OUTPUT via Pydantic response_format
Stage 3  check_guardrails() – deterministic: legal-move + opening-name checks
Stage 4  critic_review()    – Gemini, separate prompt, STRUCTURED OUTPUT (Generator/Critic)

Move vocabulary (keep this straight throughout):
  fen_before        – position BEFORE the move; side_that_moved is to move here
  fen_after         – position AFTER  the move; side_to_move_next is to move here
  better_alternatives – moves side_that_moved COULD HAVE PLAYED in fen_before
  next_moves          – good moves for side_to_move_next in fen_after
"""

import json
import re
import time
from pathlib import Path
from typing import Optional

import chess
import litellm
from pydantic import BaseModel

import engine
import openings

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MODEL            = "vertex_ai/gemini-3.5-flash-lite"
VERTEX_LOCATION  = "global"
MISTAKE_CP       = 100   # ≥1 pawn loss = mistake
BLUNDER_CP       = 300
MAX_GUARDRAIL_RETRIES = 2

# ---------------------------------------------------------------------------
# Opening definitions (defining-move sequences, one entry per opening id)
# ---------------------------------------------------------------------------

DEFINING_MOVES: dict[str, list[str]] = {
    "italian_game":   ["e2e4", "e7e5", "g1f3", "b8c6", "f1c4"],
    "scotch_game":    ["e2e4", "e7e5", "g1f3", "b8c6", "d2d4", "e5d4", "f3d4"],
    "london_system":  ["d2d4", "d7d5", "c1f4"],
    "queens_gambit":  ["d2d4", "d7d5", "c2c4"],
    "vienna_game":    ["e2e4", "e7e5", "b1c3"],
    "caro_kann":      ["e2e4", "c7c6", "d2d4", "d7d5"],
    "scandinavian":   ["e2e4", "d7d5", "e4d5", "d8d5", "b1c3", "d5a5"],
    "french_defense": ["e2e4", "e7e6", "d2d4", "d7d5"],
}

# ---------------------------------------------------------------------------
# Opening info (lazy-loaded from data/openings_info.json)
# ---------------------------------------------------------------------------

_openings_info: Optional[dict] = None


def _ensure_openings_info() -> dict:
    global _openings_info
    if _openings_info is None:
        path = Path(__file__).parent / "data" / "openings_info.json"
        with open(path) as f:
            _openings_info = json.load(f)
    return _openings_info


def _defining_sans(opening_id: str) -> list[str]:
    """Return SAN of each defining move, computed fresh from the UCI list."""
    board = chess.Board()
    sans: list[str] = []
    for uci in DEFINING_MOVES.get(opening_id, []):
        m = chess.Move.from_uci(uci)
        sans.append(board.san(m))
        board.push(m)
    return sans


def get_opening_info(opening_id: str) -> Optional[dict]:
    """Return opening summary + defining moves for the /opening/{id} endpoint."""
    info = _ensure_openings_info()
    op = info.get(opening_id)
    if op is None:
        return None
    return {
        **op,
        "defining_moves":     DEFINING_MOVES.get(opening_id, []),
        "defining_moves_san": _defining_sans(opening_id),
    }


# ---------------------------------------------------------------------------
# SAN regex — prose scanning for hallucinated moves.
# Bare pawn pushes (e4, d5) are excluded; they read as square references.
# We catch: piece moves, pawn captures, castling, and pawn pushes that
# immediately follow a move-number annotation (1.e4 / 2...d5).
# ---------------------------------------------------------------------------

_SAN_RE = re.compile(
    r"(?:"
    r"(?:(?<=\d\.)|(?<=\.\.\.))[a-h][1-8](?:=[QRBN])?[+#]?"   # 1.e4 / 2...d5
    r"|\b[KQRBN][a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?[+#]?"   # piece moves
    r"|\b[a-h]x[a-h][1-8](?:=[QRBN])?[+#]?"                   # pawn captures
    r"|\bO-O-O[+#]?|\bO-O[+#]?"                                # castling
    r")"
)

# ---------------------------------------------------------------------------
# Opening-family name set (lazy-loaded from opening_names.json)
# Used by check_guardrails to detect wrong-opening mentions in prose.
# ---------------------------------------------------------------------------

_known_families: Optional[set[str]] = None


def _load_known_families() -> set[str]:
    path = Path(__file__).parent / "data" / "opening_names.json"
    with open(path) as f:
        names_data = json.load(f)
    families: set[str] = set()
    for entry in names_data.values():
        name = entry.get("name", "")
        if name:
            family = name.split(":")[0].strip()
            families.add(family.lower().replace("defence", "defense"))
    return families


def _ensure_families() -> None:
    global _known_families
    if _known_families is None:
        _known_families = _load_known_families()


def _get_family(opening_name: str) -> str:
    if not opening_name:
        return ""
    return opening_name.split(":")[0].strip().lower().replace("defence", "defense")


def _families_compatible(a: str, b: str) -> bool:
    """True when two family names refer to the same opening."""
    a = a.lower().replace("defence", "defense")
    b = b.lower().replace("defence", "defense")
    if a == b:
        return True
    # Queen's Gambit with/without Declined / Accepted all match
    if a.startswith("queen's gambit") and b.startswith("queen's gambit"):
        return True
    # Strip terminal type-word then compare (e.g. Italian Game ↔ Italian Opening)
    type_words = {"game", "defense", "opening", "gambit", "system", "attack", "variation"}
    a_w = a.split()
    b_w = b.split()
    if a_w and a_w[-1] in type_words:
        a_w = a_w[:-1]
    if b_w and b_w[-1] in type_words:
        b_w = b_w[:-1]
    return bool(a_w) and a_w == b_w


# ---------------------------------------------------------------------------
# Repertoire helper — detects deviation from the chosen opening's sequence
# ---------------------------------------------------------------------------

def _repertoire_next(opening_id: str, fen_before: str, move_uci: str) -> dict:
    """Check if move_uci follows the defining sequence for opening_id.

    Returns:
        in_sequence   – True if fen_before is one of the defining-sequence positions
        deviated      – True if the move played differs from the expected sequence move
        expected_san  – what the sequence expects (populated only when deviated=True)
        next_san      – the next move in the sequence after this one (if still in sequence)
    """
    defining = DEFINING_MOVES.get(opening_id, [])
    if not defining:
        return {"in_sequence": False, "deviated": False, "expected_san": None, "next_san": None}

    board = chess.Board()
    for i, uci in enumerate(defining):
        if board.epd() == chess.Board(fen_before).epd():
            expected_san = board.san(chess.Move.from_uci(uci))
            deviated = (move_uci != uci)
            if not deviated and i + 1 < len(defining):
                board.push_uci(uci)
                next_san = board.san(chess.Move.from_uci(defining[i + 1]))
            else:
                next_san = None
            return {
                "in_sequence": True,
                "deviated":    deviated,
                "expected_san": expected_san if deviated else None,
                "next_san":     next_san,
            }
        board.push_uci(uci)

    return {"in_sequence": False, "deviated": False, "expected_san": None, "next_san": None}


# ---------------------------------------------------------------------------
# Pydantic output schemas  (STRUCTURED OUTPUT — concept #1)
# ---------------------------------------------------------------------------

class Alternative(BaseModel):
    san: str    # must be legal in fen_BEFORE (a move the mover could have played instead)
    reason: str


class NextMove(BaseModel):
    san: str    # must be legal in fen_AFTER  (a move for side_to_move_next)
    reason: str


class CoachDraft(BaseModel):
    headline: str           # ≤10 words: what just happened
    explanation: str        # 2–4 sentences: what the move does and why
    plan: str               # 1–2 sentences: what to watch for / what comes next
    better_alternatives: list[Alternative]  # only when move was mistake/blunder/rare/out_of_book
    next_moves: list[NextMove]              # up to 2 moves for side_to_move_next


class CriticResponse(BaseModel):
    approved: bool
    issues: list[str]


# ---------------------------------------------------------------------------
# Material threat helper
# ---------------------------------------------------------------------------

_PIECE_NAMES = {
    chess.PAWN:   "pawn",
    chess.KNIGHT: "knight",
    chess.BISHOP: "bishop",
    chess.ROOK:   "rook",
    chess.QUEEN:  "queen",
    chess.KING:   "king",
}


def _detect_material_threat(fen_after: str, best_reply_uci: str,
                             best_reply_san: str, eval_drop: int) -> Optional[str]:
    """Return a string like 'Nxe5 wins a pawn' if Stockfish's best reply is a
    winning capture *and* the move being analyzed already dropped eval by >= 50 cp.
    Returns None otherwise."""
    if eval_drop < 50 or not best_reply_uci or not best_reply_san:
        return None
    board = chess.Board(fen_after)
    try:
        m = chess.Move.from_uci(best_reply_uci)
        if m not in board.legal_moves:
            return None
        if board.is_capture(m):
            captured = board.piece_at(m.to_square)
            piece_name = _PIECE_NAMES.get(
                captured.piece_type if captured else chess.PAWN, "piece"
            )
            return f"{best_reply_san} wins a {piece_name}"
    except Exception:
        pass
    return None


# ---------------------------------------------------------------------------
# Stage 1: gather_facts  (deterministic)
# ---------------------------------------------------------------------------

def _fmt_cands(cands: list[dict]) -> str:
    """Format a candidate list for the prompt."""
    parts = []
    for c in cands:
        note_parts = []
        if c.get("pct") is not None:
            note_parts.append(f"book {c['pct']}%")
        if c.get("score_cp") is not None:
            note_parts.append(f"eval {c['score_cp']/100:+.1f}")
        elif c.get("mate") is not None:
            note_parts.append(f"M{abs(c['mate'])}")
        parts.append(c["san"] + (f" ({', '.join(note_parts)})" if note_parts else ""))
    return ", ".join(parts) if parts else "(none)"


def gather_facts(opening_id: str, user_color: str, fen_before: str, move_uci: str) -> dict:
    """Validate the move and collect all deterministic data the LLM stages need."""
    board_before = chess.Board(fen_before)

    # Validate move with python-chess (GUARDRAILS concept: illegal → reject before LLM)
    try:
        move = chess.Move.from_uci(move_uci)
    except ValueError as exc:
        raise ValueError(f"Invalid UCI: {move_uci}") from exc
    if move not in board_before.legal_moves:
        raise ValueError(f"Illegal move {move_uci} in this position")

    move_san = board_before.san(move)
    mover_is_white = (board_before.turn == chess.WHITE)
    side_that_moved  = "white" if mover_is_white else "black"
    side_to_move_next = "black" if mover_is_white else "white"

    board_after = board_before.copy()
    board_after.push(move)
    fen_after = board_after.fen()

    # Opening book
    book_before = openings.lookup(fen_before)
    book_class_result = openings.classify_move(fen_before, move_uci)
    book_after  = openings.lookup(fen_after)

    # Stockfish evals + multipv=3 candidates (depth 12 for quality)
    sf_before = engine.evaluate(fen_before, depth=12, multipv=3)
    sf_after  = engine.evaluate(fen_after,  depth=12, multipv=3)

    bcp, acp = sf_before.get("score_cp"), sf_after.get("score_cp")

    # Centipawn loss from the mover's perspective (positive = bad move)
    if bcp is not None and acp is not None:
        eval_drop = max(0, (bcp - acp) if mover_is_white else (acp - bcp))
    else:
        eval_drop = 0

    # Normalize evals: positive = side_that_moved is winning
    eval_before_mover = (bcp if mover_is_white else -bcp) if bcp is not None else None
    eval_after_mover  = (acp if mover_is_white else -acp) if acp is not None else None

    # Move class: Stockfish overrides book only for rare/out-of-book moves
    book_cls = book_class_result["classification"]
    if book_cls in ("out_of_book", "rare"):
        if eval_drop >= BLUNDER_CP:
            move_class = "blunder"
        elif eval_drop >= MISTAKE_CP:
            move_class = "mistake"
        else:
            move_class = book_cls
    else:
        move_class = book_cls

    # ---- Candidate alternatives (fen_before, excluding the move played) ----
    cand_alts: list[dict] = []
    seen_ucis: set[str] = {move_uci}
    for c in sf_before.get("candidates", []):
        if c["uci"] not in seen_ucis:
            cand_alts.append({**c, "source": "engine"})
            seen_ucis.add(c["uci"])
    for m in book_before.get("moves", [])[:5]:
        if m["uci"] not in seen_ucis:
            cand_alts.append({"san": m["san"], "uci": m["uci"], "pct": m["pct"], "source": "book"})
            seen_ucis.add(m["uci"])

    # ---- Candidate next moves (fen_after) ----
    cand_next: list[dict] = []
    seen_ucis_next: set[str] = set()
    for c in sf_after.get("candidates", []):
        if c["uci"] not in seen_ucis_next:
            cand_next.append({**c, "source": "engine"})
            seen_ucis_next.add(c["uci"])
    for m in book_after.get("moves", [])[:5]:
        if m["uci"] not in seen_ucis_next:
            cand_next.append({"san": m["san"], "uci": m["uci"], "pct": m["pct"], "source": "book"})
            seen_ucis_next.add(m["uci"])

    # ---- Repertoire info ----
    rep = _repertoire_next(opening_id, fen_before, move_uci)

    # ---- Material threat: does Stockfish's best reply capture something? ----
    material_threat = _detect_material_threat(
        fen_after,
        sf_after.get("best_move_uci", ""),
        sf_after.get("best_move_san", ""),
        eval_drop,
    )

    # ---- Book alternatives (kept for safe_fallback) ----
    book_alts = [m for m in book_before.get("moves", [])[:5] if m["uci"] != move_uci]

    return {
        "opening_id":         opening_id,
        "move_san":           move_san,
        "move_uci":           move_uci,
        "fen_before":         fen_before,
        "fen_after":          fen_after,
        "mover_is_white":     mover_is_white,
        "side_that_moved":    side_that_moved,
        "side_to_move_next":  side_to_move_next,
        "opening": {
            "name": book_after.get("name"),
            "eco":  book_after.get("eco"),
        },
        "move_class":         move_class,
        "book_class":         book_cls,
        "share_pct":          book_class_result.get("pct", 0.0),
        "eval_before_mover":  eval_before_mover,
        "eval_after_mover":   eval_after_mover,
        "eval_drop":          eval_drop,
        # Stockfish bests (kept for fallback + critic)
        "best_alternative_san": sf_before.get("best_move_san", ""),
        "best_alternative_uci": sf_before.get("best_move_uci", ""),
        "best_reply_san":    sf_after.get("best_move_san", ""),
        "best_reply_uci":    sf_after.get("best_move_uci", ""),
        "pv_after_sans":     sf_after.get("pv_sans", []),
        # Candidate lists (coach must pick only from these)
        "candidate_alternatives": cand_alts,
        "candidate_next_moves":   cand_next,
        # Book moves (for display / fallback)
        "book_alternatives": book_alts,
        "book_replies":      book_after.get("moves", [])[:5],
        # Repertoire
        "repertoire": rep,
        # Material threat (None or string like "Nxe5 wins a pawn")
        "material_threat": material_threat,
        # Filled in by analyze() after gather_facts returns
        "mode":          "both",
        "is_user_move":  True,
        "opening_info":  {},
    }


# ---------------------------------------------------------------------------
# Stage 2: coach_draft  (Gemini, STRUCTURED OUTPUT)
# ---------------------------------------------------------------------------

def build_coach_instructions(facts: dict) -> str:
    """Build the system prompt for the coach LLM call.

    Incorporates: opening summary (idea / plan / watch-out), user color,
    mode (both_sides vs sparring), and whether the move was made by the
    user or the opponent.  Called once per analyze() request.
    """
    op      = facts["opening"]
    op_name = op.get("name") or "this opening"
    eco     = op.get("eco") or ""
    stm     = facts["side_that_moved"]
    stn     = facts["side_to_move_next"]

    # --- Mover description depends on mode ---
    if facts["mode"] == "sparring":
        mover_desc = "You just played" if facts["is_user_move"] else "Your opponent just played"
        next_desc  = "you" if not facts["is_user_move"] else "your opponent"
    else:
        mover_desc = f"{stm.capitalize()} just played"
        next_desc  = stn

    cand_alts = facts["candidate_alternatives"]
    cand_next = facts["candidate_next_moves"]
    alt_str   = _fmt_cands(cand_alts) if cand_alts else "(none in book or engine)"
    next_str  = _fmt_cands(cand_next) if cand_next else "(none in book or engine)"

    pv_str = " ".join(facts.get("pv_after_sans", [])[:4]) or "not available"

    if facts["eval_drop"] >= BLUNDER_CP:
        quality = (f"This was a blunder (lost ~{facts['eval_drop']} cp). "
                   f"The best move was {facts['best_alternative_san']}.")
    elif facts["eval_drop"] >= MISTAKE_CP:
        quality = (f"This was a mistake (lost ~{facts['eval_drop']} cp). "
                   f"The best move was {facts['best_alternative_san']}.")
    elif facts["move_class"] == "main_line":
        quality = f"This is the most popular move here ({facts['share_pct']}% of games)."
    elif facts["move_class"] == "sideline":
        quality = f"This is a solid sideline ({facts['share_pct']}% of games)."
    else:
        quality = "The position is roughly balanced."

    rep = facts.get("repertoire", {})
    is_user_move = facts.get("is_user_move", True)
    show_alts = (
        facts["move_class"] in ("blunder", "mistake")
        or (is_user_move and rep.get("deviated", False))
        or facts["eval_drop"] >= 50
    )

    # --- Repertoire note ---
    rep_note = ""
    if rep.get("deviated") and rep.get("expected_san"):
        opening_id  = facts.get("opening_id", "")
        oi          = facts.get("opening_info", {})
        opening_ref = oi.get("line") or op_name
        rep_note = (
            f"\n## Repertoire note\n"
            f"This move deviates from the {op_name} sequence. "
            f"The opening typically plays {rep['expected_san']} here ({opening_ref}). "
            f"Mention this in your explanation: say exactly which move the opening calls for and why.\n"
        )
    elif rep.get("in_sequence") and rep.get("next_san"):
        rep_note = (
            f"\n## Repertoire note\n"
            f"This move follows the {op_name} sequence. "
            f"The typical next move in this line is {rep['next_san']}. "
            f"You may mention this in your plan if it fits naturally.\n"
        )

    # --- Opening summary section ---
    oi = facts.get("opening_info", {})
    opening_summary = ""
    if oi:
        opening_summary = (
            f"\n## Opening you are studying: {op_name}\n"
            f"Line: {oi.get('line', '')}\n"
            f"Idea: {oi.get('idea', '')}\n"
            f"Plan: {oi.get('plan', '')}\n"
            f"Watch out: {oi.get('watch_out', '')}\n"
        )

    # --- Material threat note ---
    material_note = ""
    if facts.get("material_threat"):
        material_note = (
            f"\n## Material threat — MUST mention in explanation\n"
            f"After this move: {facts['material_threat']}. "
            f"Your explanation MUST state this explicitly "
            f"(e.g. 'this leaves the piece undefended and can be captured').\n"
        )

    return f"""You are a friendly chess coach for beginners.
{opening_summary}
## This move
{mover_desc}: {facts['move_san']}
  Position BEFORE the move (fen_before): {facts['fen_before']}
  Position AFTER  the move (fen_after):  {facts['fen_after']}
It is now {next_desc}'s turn to move.

## Ground truth — do NOT contradict these facts
Opening: {op_name}{' (' + eco + ')' if eco else ''}
Quality: {quality}
Stockfish best line after this move: {pv_str}
{rep_note}{material_note}
## Task
Write a beginner coaching comment as JSON:

  headline       – one sentence (≤10 words) on what just happened
  explanation    – 2–4 sentences: what the move does, why it is played, its effect on the game
  plan           – 1–2 sentences on what to watch for from here

  better_alternatives – {"up to 2 moves " + stm.upper() + " could have played INSTEAD." if show_alts else "MUST BE AN EMPTY LIST — the move was good."}
                        These are from fen_BEFORE. ONLY use from: [{alt_str}]
                        Each san MUST be legal for {stm.upper()} in fen_before.

  next_moves     – up to 2 moves for {stn.upper()} from fen_AFTER.
                   These are played AFTER {facts['move_san']}, in fen_after.
                   ONLY use from: [{next_str}]
                   Each san MUST be legal for {stn.upper()} in fen_after.

## Hard rules
- Do NOT name any opening other than "{op_name}"
- Do NOT mention centipawns, eval scores, or Stockfish
- Write for someone who just learned the rules
- better_alternatives are for {stm.upper()} (from fen_before); next_moves are for {stn.upper()} (from fen_after)
- Never mix them up
- ONLY pick moves from the candidate lists provided above — do not invent moves"""


def coach_draft(facts: dict, feedback: Optional[list[str]] = None) -> tuple[CoachDraft, dict]:
    """Call Gemini for a coaching draft. Returns (CoachDraft, usage_info)."""
    messages = [{"role": "system", "content": build_coach_instructions(facts)}]
    if feedback:
        messages.append({
            "role": "user",
            "content": (
                "Your previous response had these issues that MUST be fixed:\n"
                + "\n".join(f"- {v}" for v in feedback)
                + "\n\nReturn a corrected JSON response."
            ),
        })
    else:
        messages.append({
            "role": "user",
            "content": f"Provide coaching for the move {facts['move_san']}.",
        })

    resp = litellm.completion(
        model=MODEL,
        vertex_location=VERTEX_LOCATION,
        messages=messages,
        response_format=CoachDraft,   # STRUCTURED OUTPUT — Pydantic schema passed to Gemini
    )
    usage = _extract_usage(resp)
    draft = CoachDraft.model_validate_json(resp.choices[0].message.content)
    return draft, usage


# ---------------------------------------------------------------------------
# Stage 3: check_guardrails  (deterministic — GUARDRAILS concept)
# ---------------------------------------------------------------------------

def _legal_sans_in(fen: str) -> set[str]:
    board = chess.Board(fen)
    return {board.san(m) for m in board.legal_moves}


def _strip_symbols(san: str) -> str:
    return san.rstrip("+#")


def check_guardrails(draft: CoachDraft, facts: dict) -> list[str]:
    """Return list of violation strings (empty = clean).

    Checks:
    1. better_alternatives must be legal in fen_BEFORE.
    2. next_moves must be legal in fen_AFTER.
    3. SAN tokens in prose must be in the known-move set (legal in both
       positions + candidate lists + engine line).
    4. No wrong opening family name in prose.
    """
    violations: list[str] = []

    legal_before = _legal_sans_in(facts["fen_before"])
    legal_after  = _legal_sans_in(facts["fen_after"])

    # Everything we'll accept in prose
    all_known_norm: set[str] = (
        {_strip_symbols(s) for s in legal_before}
        | {_strip_symbols(s) for s in legal_after}
        | {_strip_symbols(c["san"]) for c in facts.get("candidate_alternatives", [])}
        | {_strip_symbols(c["san"]) for c in facts.get("candidate_next_moves", [])}
        | {_strip_symbols(s) for s in facts.get("pv_after_sans", [])}
    )
    if facts.get("best_alternative_san"):
        all_known_norm.add(_strip_symbols(facts["best_alternative_san"]))
    if facts.get("best_reply_san"):
        all_known_norm.add(_strip_symbols(facts["best_reply_san"]))

    # 1. better_alternatives must be legal in fen_before
    legal_before_norm = {_strip_symbols(s) for s in legal_before}
    for alt in draft.better_alternatives:
        if _strip_symbols(alt.san) not in legal_before_norm:
            violations.append(
                f"better_alternatives: '{alt.san}' is not legal in fen_before "
                f"(where {facts['side_that_moved']} moves)"
            )

    # 2. next_moves must be legal in fen_after
    legal_after_norm = {_strip_symbols(s) for s in legal_after}
    for nm in draft.next_moves:
        if _strip_symbols(nm.san) not in legal_after_norm:
            violations.append(
                f"next_moves: '{nm.san}' is not legal in fen_after "
                f"(where {facts['side_to_move_next']} moves)"
            )

    # 3. Scan prose for hallucinated move tokens
    prose = " ".join([draft.headline, draft.explanation, draft.plan])
    for token in _SAN_RE.findall(prose):
        if len(token) < 2:
            continue
        if _strip_symbols(token) not in all_known_norm:
            violations.append(
                f"prose mentions '{token}' which is not in the known move set"
            )

    # 4. Opening family name consistency (string-search, no regex)
    _ensure_families()
    correct_name   = facts["opening"].get("name") or ""
    correct_family = _get_family(correct_name)
    if correct_family and _known_families:
        prose_norm = prose.lower().replace("defence", "defense")
        # Sort longest first so "Queen's Gambit Declined" matches before "Queen's Gambit"
        for family in sorted(_known_families, key=len, reverse=True):
            if family in prose_norm and not _families_compatible(family, correct_family):
                violations.append(
                    f"prose mentions opening '{family}' but correct opening is '{correct_name}'"
                )
                break  # one family-name violation is enough per draft

    return violations


# ---------------------------------------------------------------------------
# Stage 4: critic_review  (Gemini, Generator/Critic pattern — concept #3)
# ---------------------------------------------------------------------------

def _critic_system(facts: dict) -> str:
    stm  = facts["side_that_moved"]
    stn  = facts["side_to_move_next"]
    pv   = " ".join(facts.get("pv_after_sans", [])[:4]) or "not available"
    return f"""You are a strict chess coach reviewer.

## Context
{stm.capitalize()} played {facts['move_san']}.
It is now {stn.capitalize()}'s turn.
  fen_before (where {stm} moved): {facts['fen_before']}
  fen_after  (where {stn} moves): {facts['fen_after']}

## Ground-truth facts
  move_class : {facts['move_class']}
  eval_drop  : {facts['eval_drop']} centipawns
  Stockfish best continuation after the move: {pv}
  opening    : {facts['opening'].get('name') or 'unknown'}

## Schema reminder
  better_alternatives = moves {stm.upper()} could have played INSTEAD (legal in fen_BEFORE)
  next_moves          = moves for {stn.upper()} from fen_AFTER

Check the draft for:
1. Factual accuracy — does it contradict the eval or Stockfish line?
2. Opening name — is it correct?
3. better_alternatives — these are for {stm.upper()} in fen_before. Do NOT reject them
   just because they are not legal in fen_after (they don't need to be).
4. next_moves — these must be for {stn.upper()} in fen_after. Reject if they are
   moves for {stm.upper()} or if they cannot be played in fen_after.
5. Beginner-appropriateness — no unexplained jargon?
6. Material threat — material_threat="{facts.get('material_threat') or ''}". If this
   is non-empty the explanation MUST clearly state it. Reject if it is absent.

Return JSON: approved (bool), issues (list of strings, empty if approved).
Be strict on factual accuracy and move-side correctness; lenient on writing style."""


def critic_review(draft: CoachDraft, facts: dict) -> tuple[dict, dict]:
    """Check the draft for factual accuracy. Returns (result_dict, usage_info)."""
    draft_text = (
        f"headline: {draft.headline}\n"
        f"explanation: {draft.explanation}\n"
        f"plan: {draft.plan}\n"
        f"better_alternatives: {[s.model_dump() for s in draft.better_alternatives]}\n"
        f"next_moves: {[s.model_dump() for s in draft.next_moves]}"
    )
    messages = [
        {"role": "system", "content": _critic_system(facts)},
        {"role": "user",   "content": f"Review this draft:\n\n{draft_text}"},
    ]
    resp = litellm.completion(
        model=MODEL,
        vertex_location=VERTEX_LOCATION,
        messages=messages,
        response_format=CriticResponse,
    )
    usage  = _extract_usage(resp)
    result = CriticResponse.model_validate_json(resp.choices[0].message.content)
    return {"approved": result.approved, "issues": result.issues}, usage


# ---------------------------------------------------------------------------
# Safe fallback (built only from facts — when guardrails fail after retries)
# Always includes at least one Stockfish move so arrows always show.
# ---------------------------------------------------------------------------

def _safe_fallback(facts: dict) -> CoachDraft:
    op_name  = facts["opening"].get("name") or "this position"
    move_san = facts["move_san"]
    mc       = facts["move_class"]

    if mc in ("blunder", "mistake"):
        headline    = f"{move_san} — a {mc} in this position."
        explanation = (
            f"{move_san} is considered a {mc} here. "
            f"The stronger move was {facts['best_alternative_san']}. "
            "Try to keep your pieces active and avoid weakening your king."
        )
        plan = "Look to regroup and create counterplay."
    elif mc == "main_line":
        headline    = f"{move_san} — the main line of {op_name}."
        explanation = (
            f"{move_san} is the most popular move here ({facts['share_pct']}% of games). "
            "You are following well-tested opening theory."
        )
        plan = "Continue developing your pieces and look to castle."
    else:
        headline    = f"{move_san} — a reasonable choice."
        explanation = "Focus on developing your pieces and controlling the center."
        plan = "Keep developing and look to castle for king safety."

    # Alternatives from fen_before: Stockfish best, then book alternatives
    alts: list[Alternative] = []
    if mc in ("blunder", "mistake", "rare", "out_of_book"):
        board_before = chess.Board(facts["fen_before"])
        seen_alts: set[str] = set()
        # Stockfish best
        best_alt = facts.get("best_alternative_san", "")
        if best_alt:
            try:
                board_before.parse_san(best_alt)
                alts.append(Alternative(san=best_alt, reason="Best move according to engine"))
                seen_alts.add(best_alt)
            except Exception:
                pass
        # Book alternatives
        for m in facts["book_alternatives"][:2]:
            if m["san"] not in seen_alts:
                try:
                    board_before.parse_san(m["san"])
                    alts.append(Alternative(san=m["san"], reason=f"Played in {m['pct']}% of games"))
                    seen_alts.add(m["san"])
                    if len(alts) >= 2:
                        break
                except Exception:
                    pass

    # Next moves from fen_after: always include Stockfish best so arrows show
    nexts: list[NextMove] = []
    board_after = chess.Board(facts["fen_after"])
    seen_next: set[str] = set()
    best_reply = facts.get("best_reply_san", "")
    if best_reply:
        try:
            board_after.parse_san(best_reply)
            nexts.append(NextMove(san=best_reply, reason="Best reply according to engine"))
            seen_next.add(best_reply)
        except Exception:
            pass
    # Fill from book replies
    for m in facts["book_replies"][:2]:
        if m["san"] not in seen_next:
            try:
                board_after.parse_san(m["san"])
                nexts.append(NextMove(san=m["san"], reason=f"Played in {m['pct']}% of games"))
                seen_next.add(m["san"])
                if len(nexts) >= 2:
                    break
            except Exception:
                pass
    # Last resort: pick any legal move from candidates
    if not nexts:
        for c in facts.get("candidate_next_moves", []):
            try:
                board_after.parse_san(c["san"])
                nexts.append(NextMove(san=c["san"], reason="Engine suggestion"))
                break
            except Exception:
                pass

    return CoachDraft(
        headline=headline, explanation=explanation, plan=plan,
        better_alternatives=alts, next_moves=nexts,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _extract_usage(resp) -> dict:
    u = getattr(resp, "usage", None)
    return {
        "prompt_tokens":     getattr(u, "prompt_tokens",     0) or 0,
        "completion_tokens": getattr(u, "completion_tokens", 0) or 0,
        "total_tokens":      getattr(u, "total_tokens",      0) or 0,
    }


# ---------------------------------------------------------------------------
# Top-level pipeline
# ---------------------------------------------------------------------------

def analyze(opening_id: str, user_color: str, fen_before: str, move_uci: str,
            mode: str = "both") -> dict:
    """Full pipeline: Facts → Coach → Guardrails → Critic → Response."""
    t0 = time.time()
    total_tokens = 0
    llm_calls    = 0
    all_violations: list[str] = []
    guardrail_retries    = 0
    critic_approved_first = True
    critic_issues: list[str] = []
    used_fallback = False

    # --- Stage 1 ---
    facts = gather_facts(opening_id, user_color, fen_before, move_uci)

    # Augment facts with request-level context for build_coach_instructions
    facts["mode"]         = mode
    facts["is_user_move"] = (facts["mover_is_white"] == (user_color == "white"))
    facts["opening_info"] = get_opening_info(opening_id) or {}

    # --- Stage 2: initial draft ---
    draft, usage = coach_draft(facts)
    total_tokens += usage["total_tokens"]
    llm_calls    += 1

    # --- Stage 3: guardrails loop ---
    violations = check_guardrails(draft, facts)
    all_violations.extend(violations)

    for _ in range(MAX_GUARDRAIL_RETRIES):
        if not violations:
            break
        guardrail_retries += 1
        draft, usage = coach_draft(facts, feedback=violations)
        total_tokens += usage["total_tokens"]
        llm_calls    += 1
        violations    = check_guardrails(draft, facts)
        all_violations.extend(violations)
    else:
        if violations:
            draft        = _safe_fallback(facts)
            used_fallback = True

    # --- Stage 4: critic ---
    critic_result, usage = critic_review(draft, facts)
    total_tokens += usage["total_tokens"]
    llm_calls    += 1

    if not critic_result["approved"]:
        critic_approved_first = False
        critic_issues = critic_result["issues"]
        draft, usage = coach_draft(facts, feedback=critic_issues)
        total_tokens += usage["total_tokens"]
        llm_calls    += 1
        post_violations = check_guardrails(draft, facts)
        if post_violations:
            all_violations.extend(post_violations)
            draft        = _safe_fallback(facts)
            used_fallback = True

    # --- Build arrows (computed in code, not by LLM) ---
    arrows: list[dict] = []
    board_after  = chess.Board(facts["fen_after"])
    board_before = chess.Board(facts["fen_before"])

    for nm in draft.next_moves:
        try:
            m = board_after.parse_san(nm.san)
            arrows.append({
                "from": chess.square_name(m.from_square),
                "to":   chess.square_name(m.to_square),
                "kind": "next_move",
            })
        except Exception:
            pass

    for alt in draft.better_alternatives:
        try:
            m = board_before.parse_san(alt.san)
            arrows.append({
                "from": chess.square_name(m.from_square),
                "to":   chess.square_name(m.to_square),
                "kind": "alternative",
            })
        except Exception:
            pass

    meta = {
        "guardrail_violations":      all_violations,
        "guardrail_retries":         guardrail_retries,
        "critic_approved_first_try": critic_approved_first,
        "critic_issues":             critic_issues,
        "used_fallback":             used_fallback,
        "llm_calls":                 llm_calls,
        "tokens":                    total_tokens,
        "latency_ms":                int((time.time() - t0) * 1000),
    }

    # --- Badge priority: blunder/mistake always win; then repertoire badges ---
    rep = facts["repertoire"]
    mc  = facts["move_class"]
    if mc in ("blunder", "mistake"):
        badge = None   # error class always wins; frontend uses move_class directly
    elif rep.get("deviated"):
        badge = "different_order"
    elif rep.get("in_sequence"):
        badge = "on_plan"
    else:
        badge = None   # frontend falls back to move_class

    return {
        "opening":    facts["opening"],
        "move":       {
            "san":       facts["move_san"],
            "class":     facts["move_class"],
            "share_pct": facts["share_pct"],
            "badge":     badge,
        },
        "eval":         {"before": facts["eval_before_mover"], "after": facts["eval_after_mover"], "drop": facts["eval_drop"]},
        "coach":        draft.model_dump(),
        "arrows":       arrows,
        "book_replies": facts["book_replies"],
        "repertoire":   rep,
        "meta":         meta,
    }


# ---------------------------------------------------------------------------
# Sparring helper (called by /sparring_move endpoint)
# ---------------------------------------------------------------------------

def sparring_reply(fen: str) -> dict:
    """Return a move for the agent to play, weighted by game frequency.
    Falls back to Stockfish (depth 6) if the position is out of book."""
    move_uci = openings.sparring_move(fen)
    board    = chess.Board(fen)

    if move_uci:
        move = chess.Move.from_uci(move_uci)
        return {"move_uci": move_uci, "move_san": board.san(move), "out_of_book": False}

    result = engine.evaluate(fen, depth=6)
    return {
        "move_uci": result.get("best_move_uci", ""),
        "move_san": result.get("best_move_san", ""),
        "out_of_book": True,
    }
