#!/usr/bin/env python3
"""Cache Lichess explorer data for our 8 openings into data/opening_tree.json.

Run locally with LICHESS_TOKEN set in .env. NEVER runs on Cloud Run.

Usage:
    uv run python scripts/cache_opening_tree.py            # full run
    uv run python scripts/cache_opening_tree.py --test-only  # one request, then exit
"""

import hashlib
import json
import os
import sys
import time
from collections import deque
from pathlib import Path

import chess
import requests

# ---------------------------------------------------------------------------
# Paths & constants
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).parent.parent
DATA_DIR = REPO_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
OUTPUT = DATA_DIR / "opening_tree.json"

EXPLORER_URL = "https://explorer.lichess.org/lichess"
RATINGS = "1200,1400,1600,1800,2000"
SPEEDS = "blitz,rapid,classical"

MAX_PLY = 14            # stop at this many half-moves from game start
OPPONENT_MIN_PCT = 10.0 # include opponent replies that appear in >= this % of games
USER_TOP_N = 2          # follow top-N moves on the user's turn
PER_OPENING_CAP = 200   # hard cap per opening; BFS order means cap trims deepest nodes
RATE_LIMIT_DELAY = 1.0  # polite pause between requests (seconds)
RETRY_WAIT = 60         # seconds to wait after a 429

# ---------------------------------------------------------------------------
# Opening definitions
# ---------------------------------------------------------------------------

OPENINGS = [
    # White openings (user plays White)
    {"name": "Italian Game",         "user_color": chess.WHITE,
     "moves": ["e2e4", "e7e5", "g1f3", "b8c6", "f1c4"]},
    {"name": "Scotch Game",          "user_color": chess.WHITE,
     "moves": ["e2e4", "e7e5", "g1f3", "b8c6", "d2d4", "e5d4", "f3d4"]},
    {"name": "London System",        "user_color": chess.WHITE,
     "moves": ["d2d4", "d7d5", "c1f4"]},
    {"name": "Queen's Gambit",       "user_color": chess.WHITE,
     "moves": ["d2d4", "d7d5", "c2c4"]},
    {"name": "Vienna Game",          "user_color": chess.WHITE,
     "moves": ["e2e4", "e7e5", "b1c3"]},
    # Black openings (user plays Black)
    {"name": "Caro-Kann Defense",    "user_color": chess.BLACK,
     "moves": ["e2e4", "c7c6", "d2d4", "d7d5"]},
    {"name": "Scandinavian Defense", "user_color": chess.BLACK,
     "moves": ["e2e4", "d7d5", "e4d5", "d8d5", "b1c3", "d5a5"]},
    {"name": "French Defense",       "user_color": chess.BLACK,
     "moves": ["e2e4", "e7e6", "d2d4", "d7d5"]},
]

# ---------------------------------------------------------------------------
# Token loading
# ---------------------------------------------------------------------------

def load_token() -> str | None:
    token = os.environ.get("LICHESS_TOKEN")
    if token:
        return token
    env_file = REPO_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line.startswith("LICHESS_TOKEN="):
                return line.split("=", 1)[1].strip().strip("\"'")
    return None

# ---------------------------------------------------------------------------
# Lichess explorer fetch with raw cache
# ---------------------------------------------------------------------------

request_count = 0


def cache_path(epd: str) -> Path:
    h = hashlib.md5(epd.encode()).hexdigest()
    return RAW_DIR / f"{h}.json"


def fetch(fen: str, token: str) -> dict | None:
    """Fetch explorer data for a FEN. Reads from raw cache when available.

    Returns parsed JSON dict, or None on a fatal error (401/403).
    Exits on unexpected errors to avoid corrupting the tree.
    """
    global request_count

    board = chess.Board(fen)
    epd = board.epd()
    cp = cache_path(epd)

    if cp.exists():
        return json.loads(cp.read_text())

    headers = {"Authorization": f"Bearer {token}"}
    params = {"fen": fen, "ratings": RATINGS, "speeds": SPEEDS}

    while True:
        time.sleep(RATE_LIMIT_DELAY)
        request_count += 1
        resp = requests.get(EXPLORER_URL, params=params, headers=headers, timeout=30)

        if resp.status_code == 429:
            print(f"\n  429 rate-limited — waiting {RETRY_WAIT}s …", flush=True)
            time.sleep(RETRY_WAIT)
            continue

        if resp.status_code in (401, 403):
            print(
                f"\nERROR: HTTP {resp.status_code} from Lichess explorer "
                f"(even with token). Stopping.",
                file=sys.stderr,
            )
            return None

        if resp.status_code != 200:
            print(f"\nERROR: HTTP {resp.status_code} for FEN {fen}", file=sys.stderr)
            sys.exit(1)

        data = resp.json()
        RAW_DIR.mkdir(parents=True, exist_ok=True)
        cp.write_text(json.dumps(data))
        return data

# ---------------------------------------------------------------------------
# Move parsing
# ---------------------------------------------------------------------------

def parse_moves(data: dict) -> list[dict]:
    """Extract move list from explorer response with game counts and % share."""
    raw = data.get("moves", [])
    total = sum(m["white"] + m["draws"] + m["black"] for m in raw)
    result = []
    for m in raw:
        games = m["white"] + m["draws"] + m["black"]
        pct = round(games / total * 100, 1) if total > 0 else 0.0
        result.append({
            "san":   m["san"],
            "uci":   m["uci"],
            "games": games,
            "pct":   pct,
            "white": m["white"],
            "draws": m["draws"],
            "black": m["black"],
        })
    return result

# ---------------------------------------------------------------------------
# Path positions (ply 0 through len(defining_moves)-1)
# ---------------------------------------------------------------------------

def add_path_positions(opening: dict, token: str, tree: dict) -> int:
    """Add every position along the opening's defining-move sequence to tree.

    Walks from the starting position (ply 0) up to but not including the
    final defining position (which explore_opening will handle as its BFS
    root).  Returns the number of new positions added.
    """
    board = chess.Board()
    added = 0

    for uci in opening["moves"]:
        epd = board.epd()
        if epd not in tree:
            data = fetch(board.fen(), token)
            if data is None:
                print("Stopping — auth error.", file=sys.stderr)
                sys.exit(1)
            opening_info = data.get("opening") or {}
            tree[epd] = {
                "total_games": data["white"] + data["draws"] + data["black"],
                "opening_name": opening_info.get("name"),
                "moves": parse_moves(data),
            }
            added += 1
            print(
                f"\r  {opening['name']} (path): {added} positions | {request_count} req total",
                end="", flush=True,
            )
        board.push_uci(uci)

    print()
    return added


# ---------------------------------------------------------------------------
# BFS tree exploration
# ---------------------------------------------------------------------------

def explore_opening(opening: dict, token: str, tree: dict) -> int:
    """BFS from the opening's defining position up to MAX_PLY.

    Returns the number of new positions added to tree.
    """
    board = chess.Board()
    for uci in opening["moves"]:
        board.push_uci(uci)

    user_color = opening["user_color"]
    added = 0

    queue: deque[chess.Board] = deque([board.copy()])
    queued_epds: set[str] = {board.epd()}

    while queue:
        if added >= PER_OPENING_CAP:
            break  # hard cap reached; BFS order means remaining nodes are deepest

        cur = queue.popleft()
        epd = cur.epd()

        if epd in tree:
            continue  # transposition already processed
        if cur.ply() > MAX_PLY:
            continue

        data = fetch(cur.fen(), token)
        if data is None:
            print("Stopping — auth error.", file=sys.stderr)
            sys.exit(1)

        moves = parse_moves(data)
        opening_info = data.get("opening") or {}

        tree[epd] = {
            "total_games": data["white"] + data["draws"] + data["black"],
            "opening_name": opening_info.get("name"),
            "moves": moves,
        }
        added += 1
        print(
            f"\r  {opening['name']}: {added} positions | {request_count} req total",
            end="", flush=True,
        )

        # Don't expand children beyond the depth limit
        if cur.ply() >= MAX_PLY:
            continue

        total_move_games = sum(m["games"] for m in moves)
        if total_move_games == 0:
            continue

        is_user_turn = (cur.turn == user_color)
        if is_user_turn:
            branches = sorted(moves, key=lambda m: m["games"], reverse=True)[:USER_TOP_N]
        else:
            branches = [m for m in moves if m["pct"] >= OPPONENT_MIN_PCT]

        for branch in branches:
            new_board = cur.copy()
            new_board.push_uci(branch["uci"])
            new_epd = new_board.epd()
            if new_epd not in tree and new_epd not in queued_epds:
                queued_epds.add(new_epd)
                queue.append(new_board)

    print()  # newline after \r progress
    return added

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    test_only = "--test-only" in sys.argv

    token = load_token()
    if not token:
        print(
            "ERROR: LICHESS_TOKEN not found.\n"
            "Add it to .env as LICHESS_TOKEN=lip_xxx or export it as an env var.",
            file=sys.stderr,
        )
        sys.exit(1)

    # --- One test request first ---
    print("=== TEST REQUEST (1.e4 position) ===")
    test_fen = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq e3 0 1"
    data = fetch(test_fen, token)
    if data is None:
        sys.exit(1)

    top3 = data.get("moves", [])[:3]
    print(json.dumps({
        "white": data["white"], "draws": data["draws"], "black": data["black"],
        "opening": data.get("opening"),
        "top_3_moves": [
            {"san": m["san"], "games": m["white"] + m["draws"] + m["black"]}
            for m in top3
        ],
    }, indent=2))
    print("=== END TEST ===\n")

    if test_only:
        print("--test-only: stopping here.")
        return

    # --- Full run ---
    tree: dict = {}
    per_opening: dict[str, int] = {}

    for opening in OPENINGS:
        print(f"\n--- {opening['name']} ---")
        add_path_positions(opening, token, tree)
        n = explore_opening(opening, token, tree)
        per_opening[opening["name"]] = n

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(tree, indent=2))

    print("\n=== DONE ===")
    print(f"Total requests : {request_count}")
    print(f"Total positions: {len(tree)}")
    for name, n in per_opening.items():
        print(f"  {name:30s} {n} new positions")
    print(f"Written → {OUTPUT}  ({OUTPUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
