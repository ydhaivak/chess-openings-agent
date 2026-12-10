# Opening Coach

Opening Coach helps beginner chess players learn their first openings. Play moves on an interactive board and after every move a coach explains what it means — grounded in Stockfish and real game data from Lichess — with guardrails and a critic that catch hallucinated chess before it reaches you.

**Live:** https://chess-openings-agent-git-858340578834.us-east1.run.app (public, no sign-in required)
Each coaching note takes ~3–6 seconds.

**Demo:** https://www.loom.com/share/2c3d4eaa215040f9a8413fe34fd97060

---

## Try these 3 tasks

### Task 1 — Spot a mistake (Italian Game, Both sides)

1. Open the app. Under "Pick an opening" select **Italian Game**.
2. Leave the mode toggle on **Both sides**.
3. Play the following moves by dragging pieces on the board (you move for both colors):
   - White: **e4** → Black: **e5** → White: **Nf3** → Black: **Nc6** → White: **Bc4**
   - Then play Black's **f6**

**Expected:**
- Moves 1–5 each show a green **On plan** badge and a "X% of games" line.
- After **f6** the badge turns red **MISTAKE**, the Eval number jumps, the note says something like "Better was: Nf6 / Bc5", and "Next ideas" shows arrows on the board pointing to White's best reply.

---

### Task 2 — Spar against the computer (Caro-Kann, Sparring)

1. Select **Caro-Kann Defense**.
2. Click **Show me the line** to watch the defining moves animate on the board.
3. Switch the mode toggle to **Sparring**. The app tells you which side you play (Black).
4. White moves first automatically. Then play:
   - **c6** (1...c6), then **d5** (2...d5), then respond to whatever White plays next.

**Expected:**
- White's moves appear on their own without you clicking.
- White's replies vary with real popularity (weighted by Lichess data); you won't see the same game every time.
- The coaching note says "you" and "your opponent" instead of "White/Black".
- The progress tracker in the opening card at the top of the coach panel checks off defining moves as they appear.

---

### Task 3 — Wrong move order (London System, Both sides)

1. Select **London System**.
2. Leave the mode on **Both sides**.
3. Play: **d4** → **d5** → **Nf3** (instead of the London's signature Bf4).

**Expected:**
- **d4** and **d5** each show a green **On plan** badge.
- **Nf3** shows a yellow **Different move order** badge.
- The coaching note states that the London System plays Bf4 here, and explains why.

---

## How it works

```
User plays a move
       │
       ▼
Stage 1 — gather_facts()   [coach.py]
  python-chess validates move
  Stockfish (depth 12, multipv 3) → eval before/after, eval drop, best reply
  Cached Lichess opening tree     → move frequency, classification
  Repertoire check                → on-plan / deviation detection
  Material-threat detection       → "Nxe5 wins a pawn" if best reply is a capture
       │
       ▼
Stage 2 — coach_draft()    [coach.py]
  Gemini (gemini-3.5-flash-lite) with DYNAMIC INSTRUCTIONS built from facts
  STRUCTURED OUTPUT (Pydantic schema) → headline, explanation, plan,
                                         better_alternatives, next_moves
       │
       ▼
Stage 3 — check_guardrails()  [coach.py]
  Deterministic: every SAN in draft checked as legal in correct position
  Wrong opening family name in prose → reject
  Violations fed back to Gemini for a retry (up to 2×); then safe fallback
       │
       ▼
Stage 4 — critic_review()   [coach.py]
  Second Gemini call, separate prompt, STRUCTURED OUTPUT (approved/issues)
  Checks factual accuracy, move-side correctness, material-threat mention
  Rejection → one re-draft then safe fallback
       │
       ▼
  Note card + arrows rendered in browser   [index.html]

Sparring mode: popularity-weighted book move from cached Lichess tree,
               Stockfish fallback when out of book. No LLM involved.
```

---

## Concepts used

| Concept | Group | File / function |
|---|---|---|
| **Structured output** | Tools & Harnesses | `coach.py` — `CoachDraft`, `CriticResponse` (Pydantic), passed as `response_format` to every LiteLLM call |
| **Guardrails** | Tools & Harnesses | `coach.py` — `check_guardrails()`: legal-move check on all SANs in the draft, opening-family name check; retries with violation list as feedback |
| **Dynamic instructions** | Tools & Harnesses | `coach.py` — `build_coach_instructions()`: prompt built fresh from facts at request time — eval quality, repertoire note, material-threat MUST-mention, opening summary, candidate move lists |
| **Generator/Critic** | Multi-Agent | `coach.py` — `coach_draft()` (Generator) + `critic_review()` (Critic); two independent Gemini calls, critic rejects and triggers a re-draft |
| **Offline eval suite** | Evaluation | `eval/run_eval.py` + `eval/positions.json`: 15 known positions with deterministic checks; 6 planted-error tests with guardrail (deterministic) and critic (pass^3) |

---

## Evaluation

Run the eval suite locally (no server needed):

```bash
uv run python eval/run_eval.py
# writes eval/results.md
```

**Results (2026-12-09, gemini-3.5-flash-lite):**
- Position checks (move class, badge, legal moves): **63/63 (100%)**
- Guardrail catch rate (illegal moves, wrong opening name): **3/3 (100%)**
- Critic pass^3 — caught in all 3 runs (false eval, missing threat, praising mistake): **9/9 (100%)**

---

## Running locally

**Requirements:** Python 3.11+, [uv](https://github.com/astral-sh/uv), Stockfish, a GCP project with Vertex AI enabled.

```bash
# 1. Auth
gcloud auth application-default login

# 2. Install Stockfish
brew install stockfish          # macOS
# or: sudo apt install stockfish  # Debian/Ubuntu

# 3. Clone and configure
git clone https://github.com/ydhaivak/chess-openings-agent.git
cd chess-openings-agent
cp .env.example .env            # then edit .env

# .env contents:
# STOCKFISH_PATH=/opt/homebrew/bin/stockfish   # if not on PATH
# LICHESS_TOKEN=lip_xxx   # only needed to rebuild the opening cache

# 4. Run
uv run python app.py
# → http://localhost:8000
```

**Rebuilding the opening cache** (not needed to run the app — `data/opening_tree.json` is committed):

```bash
uv run python scripts/cache_opening_tree.py
```

This requires `LICHESS_TOKEN` in `.env`. The script is never called at runtime.

---

## Data & credits

- **Opening data:** [Lichess opening explorer](https://lichess.org/api#tag/Opening-Explorer) (CC0) + [lichess-org/chess-openings](https://github.com/lichess-org/chess-openings) dataset (CC0)
- **Engine:** [Stockfish](https://stockfishchess.org/) (GPL-3.0)
- **Piece set:** cburnett by Colin M.L. Burnett, from [lichess-org/lila](https://github.com/lichess-org/lila/tree/master/public/piece/cburnett) (BSD 2-Clause). No modifications made.
- **Board & rules:** [chessboard.js](https://chessboardjs.com/) (MIT) + [chess.js](https://github.com/jhlywa/chess.js) (BSD 2-Clause)
- Not affiliated with Chess.com or Lichess.
- Built with AI coding assistance (Claude by Anthropic).

---

## Limits

- 8 openings (Italian, Scotch, London, Queen's Gambit, Vienna, Caro-Kann, Scandinavian, French).
- Opening book covers ~14 half-moves at 1200–2000 Lichess rating.
- Rate limit: 60 coaching notes per session per hour; 1,000 global per hour.
