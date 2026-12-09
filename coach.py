"""
/analyze pipeline — four clearly named stages so each class concept is easy to point to.

Stage 1  gather_facts()     – deterministic (python-chess + Stockfish + opening book)
Stage 2  coach_draft()      – Gemini, STRUCTURED OUTPUT via Pydantic response_format
Stage 3  check_guardrails() – deterministic: legal-move + opening-name checks
Stage 4  critic_review()    – Gemini, separate prompt, STRUCTURED OUTPUT (Generator/Critic)

Move vocabulary (keep this straight throughout):
  fen_before        – position BEFORE the move; side_that_moved is to move here
  fen_after         – position AFTER the move;  side_to_move_next is to move here
  better_alternatives – moves side_that_moved COULD HAVE PLAYED in fen_before
  next_moves          – good moves for side_to_move_next in fen_after
"""

import re
import time
from typing import Optional

import chess
import litellm
from pydantic import BaseModel

import engine
import openings

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MODEL = "vertex_ai/gemini-3.5-flash-lite"
VERTEX_LOCATION = "global"
MISTAKE_CP = 150
BLUNDER_CP = 300
MAX_GUARDRAIL_RETRIES = 2

# Matches SAN move tokens in prose.  Bare pawn pushes (e4, d5) are excluded —
# they appear constantly as square references ("control the e4 square") and
# generate too many false positives.  We catch:
#   • piece moves:    Nf6, Bxc4, Qd1xd4, Rxe8+
#   • pawn captures:  exd5, dxc4=Q
#   • castling:       O-O, O-O-O
#   • pawn pushes only when preceded by a move number: 1.e4 or 2...d5
_SAN_RE = re.compile(
    r"(?:"
    r"(?:(?<=\d\.)|(?<=\.\.\.))[a-h][1-8](?:=[QRBN])?[+#]?"  # e.g. 1.e4 / 2...d5
    r"|\b[KQRBN][a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?[+#]?"  # piece moves
    r"|\b[a-h]x[a-h][1-8](?:=[QRBN])?[+#]?"                  # pawn captures
    r"|\bO-O-O[+#]?|\bO-O[+#]?"                               # castling
    r")"
)
_OPENING_RE = re.compile(
    r"\b([A-Z][a-z]+(?:\s+[A-Za-z\-]+)*\s+"
    r"(?:Game|Defense|Defence|Opening|Gambit|System|Attack|Variation))\b"
)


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
# Stage 1: gather_facts  (deterministic)
# ---------------------------------------------------------------------------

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

    # Opening book — look up BOTH positions
    book_before = openings.lookup(fen_before)   # alternatives for the mover
    book_class_result = openings.classify_move(fen_before, move_uci)
    book_after  = openings.lookup(fen_after)    # replies for side_to_move_next

    # Stockfish evals (depth 12 for quality)
    eval_before = engine.evaluate(fen_before, depth=12)
    eval_after  = engine.evaluate(fen_after,  depth=12)

    bcp, acp = eval_before.get("score_cp"), eval_after.get("score_cp")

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

    # Book alternatives: top book moves in fen_before EXCLUDING the move played
    book_alts = [m for m in book_before.get("moves", [])[:5] if m["uci"] != move_uci]

    return {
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
        # In fen_before: what the mover could have played instead
        "best_alternative_san": eval_before.get("best_move_san", ""),
        "best_alternative_uci": eval_before.get("best_move_uci", ""),
        "book_alternatives":    book_alts,
        # In fen_after: what happens next
        "best_reply_san":    eval_after.get("best_move_san", ""),
        "best_reply_uci":    eval_after.get("best_move_uci", ""),
        "pv_after_sans":     eval_after.get("pv_sans", []),
        "book_replies":      book_after.get("moves", [])[:5],
    }


# ---------------------------------------------------------------------------
# Stage 2: coach_draft  (Gemini, STRUCTURED OUTPUT)
# ---------------------------------------------------------------------------

def _allowed_alternative_sans(facts: dict) -> list[str]:
    """SANs from fen_before that are valid for better_alternatives."""
    seen: set[str] = set()
    result = []
    for m in facts["book_alternatives"]:
        if m["san"] not in seen:
            seen.add(m["san"]); result.append(m["san"])
    best = facts.get("best_alternative_san", "")
    if best and best not in seen:
        result.append(best)
    return result


def _allowed_next_sans(facts: dict) -> list[str]:
    """SANs from fen_after that are valid for next_moves."""
    seen: set[str] = set()
    result = []
    for m in facts["book_replies"]:
        if m["san"] not in seen:
            seen.add(m["san"]); result.append(m["san"])
    for san in facts.get("pv_after_sans", []):
        if san not in seen:
            seen.add(san); result.append(san)
    best = facts.get("best_reply_san", "")
    if best and best not in seen:
        result.append(best)
    return result


def _coach_system(facts: dict) -> str:
    op      = facts["opening"]
    op_name = op.get("name") or "this opening"
    eco     = op.get("eco") or ""
    stm     = facts["side_that_moved"]
    stn     = facts["side_to_move_next"]

    alt_sans  = _allowed_alternative_sans(facts)
    next_sans = _allowed_next_sans(facts)
    alt_str   = ", ".join(alt_sans)  if alt_sans  else "(none in book)"
    next_str  = ", ".join(next_sans) if next_sans else "(none in book)"

    pv_str = " ".join(facts.get("pv_after_sans", [])[:4]) or "not available"
    replies_str = ", ".join(
        f"{m['san']} ({m['pct']}%)" for m in facts["book_replies"][:4]
    ) or "none in book"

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

    show_alts = facts["move_class"] in ("blunder", "mistake", "rare", "out_of_book")

    return f"""You are a friendly chess coach for beginners.

## Positions and sides
{stm.capitalize()} just played: {facts['move_san']}
  Position BEFORE the move (fen_before): {facts['fen_before']}
  Position AFTER  the move (fen_after):  {facts['fen_after']}
It is now {stn.capitalize()}'s turn to move.

## Ground truth — do NOT contradict these facts
Opening: {op_name}{' (' + eco + ')' if eco else ''}
Quality: {quality}
Stockfish best line after this move: {pv_str}
Common replies at this level: {replies_str}

## Task
Write a beginner coaching comment as JSON:

  headline       – one sentence (≤10 words) on what just happened
  explanation    – 2–4 sentences: what the move does, why it is played, its effect on the game
  plan           – 1–2 sentences on what to watch for from here

  better_alternatives – {"up to 2 moves " + stm.upper() + " could have played INSTEAD." if show_alts else "MUST BE AN EMPTY LIST — the move was good."}
                        These are from fen_BEFORE. ONLY use from: [{alt_str}]
                        Each san must be legal for {stm.upper()} in fen_before.

  next_moves     – up to 2 moves for {stn.upper()} from fen_AFTER.
                   These are played AFTER {facts['move_san']}, in fen_after.
                   ONLY use from: [{next_str}]
                   Each san must be legal for {stn.upper()} in fen_after.

## Hard rules
- Do NOT name any opening other than "{op_name}"
- Do NOT mention centipawns, eval scores, or Stockfish
- Write for someone who just learned the rules
- better_alternatives are for {stm.upper()} (from fen_before); next_moves are for {stn.upper()} (from fen_after)
- Never mix them up"""


def coach_draft(facts: dict, feedback: Optional[list[str]] = None) -> tuple[CoachDraft, dict]:
    """Call Gemini for a coaching draft. Returns (CoachDraft, usage_info)."""
    messages = [{"role": "system", "content": _coach_system(facts)}]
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
    3. SAN tokens in prose must be legal in fen_before OR fen_after
       OR appear in Stockfish line OR in book moves.
    4. No wrong opening name in prose.
    """
    violations: list[str] = []

    legal_before = _legal_sans_in(facts["fen_before"])
    legal_after  = _legal_sans_in(facts["fen_after"])

    # Everything we'll accept in prose (both positions + book + engine lines)
    all_known_norm: set[str] = (
        {_strip_symbols(s) for s in legal_before}
        | {_strip_symbols(s) for s in legal_after}
        | {_strip_symbols(m["san"]) for m in facts["book_alternatives"]}
        | {_strip_symbols(m["san"]) for m in facts["book_replies"]}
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
                f"prose mentions '{token}' which is not in the known move set "
                f"(legal in fen_before, fen_after, book, or Stockfish line)"
            )

    # 4. Opening name consistency
    correct_name = (facts["opening"].get("name") or "").lower()
    if correct_name:
        for mention in _OPENING_RE.findall(prose):
            m_lower = mention.lower()
            if m_lower != correct_name and not correct_name.startswith(m_lower):
                violations.append(
                    f"prose mentions opening '{mention}' but the correct opening is "
                    f"'{facts['opening']['name']}'"
                )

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

    # Alternatives from fen_before (only for poor moves)
    alts: list[Alternative] = []
    if mc in ("blunder", "mistake", "rare", "out_of_book"):
        board_before = chess.Board(facts["fen_before"])
        for m in facts["book_alternatives"][:2]:
            try:
                board_before.parse_san(m["san"])
                alts.append(Alternative(san=m["san"], reason=f"Played in {m['pct']}% of games"))
            except Exception:
                pass

    # Next moves from fen_after
    nexts: list[NextMove] = []
    board_after = chess.Board(facts["fen_after"])
    for m in facts["book_replies"][:2]:
        try:
            board_after.parse_san(m["san"])
            nexts.append(NextMove(san=m["san"], reason=f"Played in {m['pct']}% of games"))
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

def analyze(opening_id: str, user_color: str, fen_before: str, move_uci: str) -> dict:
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
        "guardrail_violations":      all_violations,   # list of strings for debugging
        "guardrail_retries":         guardrail_retries,
        "critic_approved_first_try": critic_approved_first,
        "critic_issues":             critic_issues,
        "used_fallback":             used_fallback,
        "llm_calls":                 llm_calls,
        "tokens":                    total_tokens,
        "latency_ms":                int((time.time() - t0) * 1000),
    }

    return {
        "opening":      facts["opening"],
        "move":         {"san": facts["move_san"], "class": facts["move_class"], "share_pct": facts["share_pct"]},
        "eval":         {"before": facts["eval_before_mover"], "after": facts["eval_after_mover"], "drop": facts["eval_drop"]},
        "coach":        draft.model_dump(),
        "arrows":       arrows,
        "book_replies": facts["book_replies"],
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
