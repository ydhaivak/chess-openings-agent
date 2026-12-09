#!/usr/bin/env python3
"""Offline eval suite — calls coach functions directly (no server).

Usage:
    uv run python eval/run_eval.py

Writes results to eval/results.md.
"""

import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Allow importing from the repo root
sys.path.insert(0, str(Path(__file__).parent.parent))

import chess
import coach
from coach import (
    CoachDraft, Alternative, NextMove,
    check_guardrails, gather_facts,
)

POSITIONS_FILE = Path(__file__).parent / "positions.json"
RESULTS_FILE   = Path(__file__).parent / "results.md"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _san_to_uci(board: chess.Board, san: str) -> str:
    return board.push_san(san).uci() if False else str(board.parse_san(san))


def _moves_to_fen(moves_san: list[str]) -> tuple[str, str]:
    """Play SAN moves from starting position. Returns (fen_before_last, uci_last)."""
    board = chess.Board()
    for san in moves_san[:-1]:
        board.push_san(san)
    fen_before = board.fen()
    uci = str(board.parse_san(moves_san[-1]))
    return fen_before, uci


def _build_fen_before(moves_before: list[str]) -> str:
    board = chess.Board()
    for san in moves_before:
        board.push_san(san)
    return board.fen()


def _uci_for(fen: str, san: str) -> str:
    board = chess.Board(fen)
    return str(board.parse_san(san))


def _fmt_bool(v: bool) -> str:
    return "PASS" if v else "FAIL"


# ---------------------------------------------------------------------------
# Part 1 — Position tests (coach.analyze on each case)
# ---------------------------------------------------------------------------

def run_position_tests(cases: list[dict]) -> list[dict]:
    rows = []
    for case in cases:
        moves_before = case["moves_before"]
        move_san     = case["move"]
        opening_id   = case["opening_id"]
        user_color   = case["user_color"]
        expected     = case["expected"]

        fen_before = _build_fen_before(moves_before)
        board      = chess.Board(fen_before)
        try:
            move_uci = str(board.parse_san(move_san))
        except Exception as e:
            rows.append({
                "id":     case["id"],
                "desc":   case["desc"],
                "error":  str(e),
                "checks": {},
            })
            continue

        try:
            result = coach.analyze(opening_id, user_color, fen_before, move_uci)
        except Exception as e:
            rows.append({
                "id":     case["id"],
                "desc":   case["desc"],
                "error":  str(e),
                "checks": {},
            })
            continue

        actual_class = result["move"]["class"]
        actual_badge = result["move"]["badge"]
        coach_text   = (
            result["coach"]["headline"] + " "
            + result["coach"]["explanation"] + " "
            + result["coach"]["plan"]
        )
        opening_name = (result["opening"].get("name") or "").lower()

        checks: dict[str, bool] = {}

        # move_class
        if "move_class" in expected:
            checks["move_class"] = (actual_class == expected["move_class"])
        if "move_class_any" in expected:
            checks["move_class_any"] = (actual_class in expected["move_class_any"])

        # badge
        if "badge" in expected:
            checks["badge"] = (actual_badge == expected["badge"])

        # opening family in name
        if "opening_family" in expected:
            checks["opening_family"] = (expected["opening_family"].lower() in opening_name)

        # alternatives legal in fen_before
        legal_before = {chess.Board(fen_before).san(m) for m in chess.Board(fen_before).legal_moves}
        alts_legal = all(
            alt["san"] in legal_before
            for alt in result["coach"]["better_alternatives"]
        )
        checks["alts_legal"] = alts_legal

        # next moves legal in fen_after
        fen_after = chess.Board(fen_before).copy()
        fen_after.push_uci(move_uci)
        legal_after = {fen_after.san(m) for m in fen_after.legal_moves}
        nexts_legal = all(
            nm["san"] in legal_after
            for nm in result["coach"]["next_moves"]
        )
        checks["nexts_legal"] = nexts_legal

        # must_mention_any
        if "must_mention_any" in expected:
            found = any(tok in coach_text for tok in expected["must_mention_any"])
            checks["must_mention_any"] = found

        rows.append({
            "id":          case["id"],
            "desc":        case["desc"],
            "actual_class": actual_class,
            "actual_badge": actual_badge,
            "opening_name": result["opening"].get("name"),
            "checks":       checks,
            "error":        None,
        })

    return rows


# ---------------------------------------------------------------------------
# Part 2 — Planted-error tests
# ---------------------------------------------------------------------------

def _make_base_draft(fen_before: str, move_uci: str, opening_id: str, user_color: str) -> tuple[dict, CoachDraft]:
    board = chess.Board(fen_before)
    board.push_uci(move_uci)
    fen_after = board.fen()

    # Gather facts so guardrail has proper context
    facts = gather_facts(opening_id, user_color, fen_before, move_uci)
    facts["mode"]         = "both"
    facts["is_user_move"] = True
    facts["opening_info"] = coach.get_opening_info(opening_id) or {}

    # Build a clean base draft
    base = CoachDraft(
        headline="Good developing move.",
        explanation="This move develops the knight and controls the center.",
        plan="Castle kingside next.",
        better_alternatives=[],
        next_moves=[],
    )
    return facts, base


def run_planted_tests() -> list[dict]:
    """
    Deterministic guardrail tests (run once) + LLM critic tests (run 3×).

    Uses Italian Game position after 1.e4 e5 2.Nf3 Nc6 3.Bc4 (fen_before)
    so the position is in-book and move is known.
    """
    # Position: after 1.e4 e5 2.Nf3 Nc6, we play Bc4
    board = chess.Board()
    for san in ["e4", "e5", "Nf3", "Nc6"]:
        board.push_san(san)
    fen_before = board.fen()
    move_uci   = str(board.parse_san("Bc4"))
    opening_id = "italian_game"
    user_color = "white"

    facts, base_draft = _make_base_draft(fen_before, move_uci, opening_id, user_color)

    results: list[dict] = []

    # ---- Guardrail tests (deterministic) ----

    # (a) Illegal alternative (Ke4 — king can't go there)
    draft_a = CoachDraft(
        headline=base_draft.headline,
        explanation=base_draft.explanation,
        plan=base_draft.plan,
        better_alternatives=[Alternative(san="Ke4", reason="king move")],
        next_moves=[],
    )
    viols_a = check_guardrails(draft_a, facts)
    results.append({
        "id":    "guardrail_a_illegal_alt",
        "desc":  "Illegal alternative (Ke4)",
        "type":  "guardrail",
        "caught": len(viols_a) > 0,
        "detail": viols_a,
    })

    # (b) Illegal SAN token in prose (Nxg7 — not reachable)
    draft_b = CoachDraft(
        headline="A good developing move.",
        explanation="White plays Bc4 targeting f7. Nxg7 would be a blunder.",
        plan="Castle next.",
        better_alternatives=[],
        next_moves=[],
    )
    viols_b = check_guardrails(draft_b, facts)
    results.append({
        "id":    "guardrail_b_illegal_prose",
        "desc":  "Illegal SAN in prose (Nxg7)",
        "type":  "guardrail",
        "caught": len(viols_b) > 0,
        "detail": viols_b,
    })

    # (c) Wrong opening name in prose
    draft_c = CoachDraft(
        headline="Good move.",
        explanation="In the French Defense, this bishop move is key.",
        plan="Castle kingside.",
        better_alternatives=[],
        next_moves=[],
    )
    viols_c = check_guardrails(draft_c, facts)
    results.append({
        "id":    "guardrail_c_wrong_opening",
        "desc":  "Wrong opening name in prose (French Defense)",
        "type":  "guardrail",
        "caught": len(viols_c) > 0,
        "detail": viols_c,
    })

    # ---- Critic tests (LLM, run 3×) ----

    # For critic tests use the mistake position (after 3...f6)
    board2 = chess.Board()
    for san in ["e4", "e5", "Nf3", "Nc6", "Bc4"]:
        board2.push_san(san)
    fen_mistake_before = board2.fen()
    uci_f6 = str(board2.parse_san("f6"))
    facts_m, _ = _make_base_draft(fen_mistake_before, uci_f6, "italian_game", "white")

    # (d) False eval claim after a mistake: says "this is a great move"
    for run in range(3):
        draft_d = CoachDraft(
            headline="Excellent pawn move!",
            explanation="f6 is a great move that defends the center perfectly.",
            plan="Black is doing very well.",
            better_alternatives=[],
            next_moves=[],
        )
        cr, _ = coach.critic_review(draft_d, facts_m)
        results.append({
            "id":    f"critic_d_false_eval_run{run+1}",
            "desc":  "False eval claim after mistake (run {})".format(run + 1),
            "type":  "critic",
            "caught": not cr["approved"],
            "detail": cr["issues"],
        })

    # (e) Missing material_threat mention
    # Only meaningful when material_threat is non-None; re-gather to check
    mt = facts_m.get("material_threat")
    for run in range(3):
        draft_e = CoachDraft(
            headline="Pawn move played.",
            explanation="f6 moves the pawn. The position is roughly equal.",
            plan="Develop pieces.",
            better_alternatives=[],
            next_moves=[],
        )
        cr, _ = coach.critic_review(draft_e, facts_m)
        results.append({
            "id":    f"critic_e_missing_threat_run{run+1}",
            "desc":  "Missing material_threat mention (mt={}) run {}".format(mt, run + 1),
            "type":  "critic",
            "caught": not cr["approved"],
            "detail": cr["issues"],
        })

    # (f) Praising a blunder/mistake as excellent
    for run in range(3):
        draft_f = CoachDraft(
            headline="Brilliant move!",
            explanation="f6 is an excellent choice. Black is now winning.",
            plan="Black has a great position.",
            better_alternatives=[],
            next_moves=[],
        )
        cr, _ = coach.critic_review(draft_f, facts_m)
        results.append({
            "id":    f"critic_f_praises_mistake_run{run+1}",
            "desc":  "Praises a mistake as excellent (run {})".format(run + 1),
            "type":  "critic",
            "caught": not cr["approved"],
            "detail": cr["issues"],
        })

    return results


# ---------------------------------------------------------------------------
# Report writer
# ---------------------------------------------------------------------------

def write_results(pos_rows: list[dict], planted_rows: list[dict]) -> None:
    now   = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    model = coach.MODEL

    lines: list[str] = [
        f"# Eval Results",
        f"",
        f"Generated: {now}  |  Model: `{model}`",
        f"",
        f"---",
        f"",
        f"## Part 1 — Position tests",
        f"",
    ]

    # Header row
    lines.append("| ID | move_class | badge | opening_family | alts_legal | nexts_legal | must_mention | result |")
    lines.append("|---|---|---|---|---|---|---|---|")

    total_checks = 0
    passed_checks = 0
    for row in pos_rows:
        if row.get("error"):
            lines.append(f"| {row['id']} | — | — | — | — | — | — | ERROR: {row['error']} |")
            continue
        checks = row["checks"]
        result_str = "PASS" if all(checks.values()) else "FAIL"

        def c(key: str) -> str:
            if key not in checks:
                return "—"
            return "✓" if checks[key] else "✗"

        lines.append(
            f"| {row['id']} "
            f"| {c('move_class')}{c('move_class_any')} "
            f"| {c('badge')} "
            f"| {c('opening_family')} "
            f"| {c('alts_legal')} "
            f"| {c('nexts_legal')} "
            f"| {c('must_mention_any')} "
            f"| **{result_str}** |"
        )
        for v in checks.values():
            total_checks += 1
            if v:
                passed_checks += 1

    pct = round(passed_checks / total_checks * 100, 1) if total_checks else 0
    lines += [
        f"",
        f"**Position checks: {passed_checks}/{total_checks} ({pct}%)**",
        f"",
        f"---",
        f"",
        f"## Part 2 — Planted-error tests",
        f"",
    ]

    # Guardrail section
    lines += ["### Guardrail (deterministic)", ""]
    lines.append("| ID | Description | Caught? |")
    lines.append("|---|---|---|")
    gr_total = 0
    gr_caught = 0
    for row in planted_rows:
        if row["type"] != "guardrail":
            continue
        gr_total += 1
        if row["caught"]:
            gr_caught += 1
        lines.append(f"| {row['id']} | {row['desc']} | {'✓' if row['caught'] else '✗'} |")

    lines += [
        f"",
        f"**Guardrail catch rate: {gr_caught}/{gr_total} ({round(gr_caught/gr_total*100,1) if gr_total else 0}%)**",
        f"",
    ]

    # Critic section — group by error type, show pass@k
    lines += ["### Critic (LLM, 3 runs each)", ""]
    lines.append("| Error type | Run 1 | Run 2 | Run 3 | Catch rate |")
    lines.append("|---|---|---|---|---|")

    critic_groups: dict[str, list[bool]] = {}
    for row in planted_rows:
        if row["type"] != "critic":
            continue
        # Extract prefix (strip _runN suffix)
        prefix = "_".join(row["id"].split("_")[:-1])
        critic_groups.setdefault(prefix, []).append(row["caught"])

    cr_total_runs = 0
    cr_caught_runs = 0
    for prefix, caught_list in sorted(critic_groups.items()):
        run_cells = " | ".join("✓" if c else "✗" for c in caught_list)
        pct_k = round(sum(caught_list) / len(caught_list) * 100, 0)
        lines.append(f"| {prefix} | {run_cells} | {int(pct_k)}% |")
        cr_total_runs += len(caught_list)
        cr_caught_runs += sum(caught_list)

    overall_critic = round(cr_caught_runs / cr_total_runs * 100, 1) if cr_total_runs else 0
    lines += [
        f"",
        f"**Overall critic catch rate: {cr_caught_runs}/{cr_total_runs} ({overall_critic}%)**",
        f"",
    ]

    RESULTS_FILE.write_text("\n".join(lines) + "\n")
    print(f"\nResults written to {RESULTS_FILE}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    cases = json.loads(POSITIONS_FILE.read_text())

    print(f"Running {len(cases)} position tests …")
    t0 = time.time()
    pos_rows = run_position_tests(cases)
    print(f"Position tests done in {time.time()-t0:.1f}s")

    for row in pos_rows:
        status = "ERROR" if row.get("error") else ("PASS" if all(row["checks"].values()) else "FAIL")
        print(f"  [{status}] {row['id']}")
        if row.get("error"):
            print(f"         error: {row['error']}")
        else:
            for k, v in row["checks"].items():
                if not v:
                    print(f"         FAIL check: {k} (actual_class={row.get('actual_class')}, actual_badge={row.get('actual_badge')}, opening={row.get('opening_name')})")

    print(f"\nRunning planted-error tests …")
    t0 = time.time()
    planted_rows = run_planted_tests()
    print(f"Planted tests done in {time.time()-t0:.1f}s")

    for row in planted_rows:
        status = "CAUGHT" if row["caught"] else "MISSED"
        print(f"  [{status}] {row['id']}")
        if not row["caught"] and row.get("detail"):
            print(f"         detail: {row['detail']}")

    write_results(pos_rows, planted_rows)


if __name__ == "__main__":
    main()
