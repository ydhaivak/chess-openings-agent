#!/usr/bin/env python3
"""Simulate Caro-Kann sparring (White = computer) and Italian sparring (Black = computer).
Calls coach.analyze() directly for each move in the defining sequence.
"""
import sys
sys.path.insert(0, '.')

import chess
import coach

DEFINING_MOVES = coach.DEFINING_MOVES


def simulate_sparring(opening_id: str, user_color: str, label: str):
    """Walk through every defining move, calling analyze() for each,
    and print coach text + badge + show_alts flag."""
    print(f"\n{'='*60}")
    print(f"{label}")
    print(f"{'='*60}")

    board = chess.Board()
    comp_color = "black" if user_color == "white" else "white"
    moves = DEFINING_MOVES[opening_id]

    for i, uci in enumerate(moves):
        mover_is_white = (board.turn == chess.WHITE)
        mover = "white" if mover_is_white else "black"
        is_user = (mover == user_color)
        role = "USER" if is_user else "COMPUTER"

        fen_before = board.fen()
        m = chess.Move.from_uci(uci)
        san = board.san(m)

        print(f"\nMove {i+1}: {san} ({mover}, {role})")

        result = coach.analyze(opening_id, user_color, fen_before, uci, mode="sparring")

        mc    = result["move"]["class"]
        badge = result["move"]["badge"]
        drop  = result["eval"]["drop"]
        alts  = result["coach"]["better_alternatives"]
        nexts = result["coach"]["next_moves"]

        print(f"  class={mc}  badge={badge}  eval_drop={drop}")
        print(f"  better_alternatives (from coach): {[a['san'] for a in alts]}")
        print(f"  next_moves: {[n['san'] for n in nexts]}")
        print(f"  HEADLINE: {result['coach']['headline']}")
        print(f"  EXPLANATION: {result['coach']['explanation']}")
        print(f"  PLAN: {result['coach']['plan']}")

        # Apply move for next iteration
        board.push(m)

    print(f"\n--- Done: {label} ---")


simulate_sparring("caro_kann", "black", "Caro-Kann Sparring (user=Black, computer=White)")
simulate_sparring("italian_game", "white", "Italian Sparring (user=White, computer=Black)")

print("\nAll tests complete.")
