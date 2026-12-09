#!/usr/bin/env python3
"""Download the Lichess chess-openings TSVs (a–e) and build data/opening_names.json.

Maps EPD (FEN without move counters) -> {eco, name}.
Replays each line's moves with python-chess to compute the EPD.
No API token required.
"""

import csv
import io
import json
import sys
from pathlib import Path

import chess
import requests

LETTERS = list("abcde")
BASE_URL = "https://raw.githubusercontent.com/lichess-org/chess-openings/master/{letter}.tsv"
OUTPUT = Path(__file__).parent.parent / "data" / "opening_names.json"


def pgn_to_epd(pgn: str) -> str:
    """Replay a PGN move string and return the resulting EPD."""
    board = chess.Board()
    for token in pgn.split():
        # Skip move numbers ("1.", "2.", ...) and black ellipses ("...")
        if token[0].isdigit() or token == "...":
            continue
        board.push_san(token)
    return board.epd()


def main() -> None:
    result: dict[str, dict] = {}

    for letter in LETTERS:
        url = BASE_URL.format(letter=letter)
        print(f"Fetching {url} ...", end=" ", flush=True)
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()

        reader = csv.DictReader(io.StringIO(resp.text), delimiter="\t")
        count = 0
        for row in reader:
            try:
                epd = pgn_to_epd(row["pgn"])
            except Exception as exc:
                print(f"\n  skip {row['eco']} {row['name']}: {exc}", file=sys.stderr)
                continue
            result[epd] = {"eco": row["eco"], "name": row["name"]}
            count += 1
        print(f"{count} openings")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"\nTotal: {len(result)} positions → {OUTPUT}")


if __name__ == "__main__":
    main()
