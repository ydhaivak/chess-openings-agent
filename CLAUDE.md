# Opening Coach

Class project (Columbia Agentic AI, solo). Due Wed 12/9, 11:59pm ET. Must be deployed to Cloud Run (continuous deploy from GitHub). The full rubric is in docs/ASSIGNMENT.md. Read it only when writing README.md, DESIGN.md or submission.json.

## What's graded (40 pts)
- Basics (2): README.md and a valid submission.json at the repo root.
- Design doc (8): DESIGN.md with 6 sections: user story, design, evaluation, token cost per task, metrics at scale, risks (and how they turned out).
- Functionality (8): deployed on Cloud Run, usable, does what the user story says. Graders wait up to 5 minutes per task.
- Concepts (8): each concept we name must clearly appear in the code.
- Creativity and risk (8): something interesting, plus a real risk reported honestly.
- Presentation (6): live demo on 12/10.

## Must exist at the repo root before submission
- README.md: project description, deployed link, 3 grader tasks with exact steps and expected results, and each concept with its file.
- DESIGN.md: the 6 sections above.
- submission.json: {"deploy_url": "...", "authors": ["<UNI>"]}

## How we work
- One step at a time. Do only the task I give. Don't build ahead or refactor unrelated code without asking.
- After each step: list files changed, how to test, and anything uncertain.
- Keep code simple. I have to explain it in class.
- Secrets go in .env (gitignored) locally and in Cloud Run env vars when deployed. Never commit them.

## What we're building
A web app where beginner chess players practice openings on an interactive board.
- The user picks one of about 8–10 beginner openings.
- Two modes (toggle): "Both sides" (the user moves for both colors) or "Sparring" (the agent plays Black, choosing replies weighted by how often real players choose them).
- After each move, the coach gives: the opening/variation name, a move class (main line / sideline / leaves book / mistake) with how often it's played, what it means for the plan, and a suggested next move shown as arrows.

## Class concepts we must clearly implement (keep each easy to point to in code)
1. Structured output: the coach returns JSON the frontend renders.
2. Guardrails: every move the LLM mentions is checked for legality with python-chess; invalid output is rejected and regenerated.
3. Generator/Critic: a Coach drafts, and a Critic checks its claims against Stockfish and the opening data.
4. Offline eval suite: known positions with deterministic checks.

Core risk: LLMs hallucinate chess. Grounding in Stockfish plus real game data should fix that. Log how often the guardrails and critic catch errors; we'll report it.

## Technical decisions
- Starter: gemini-web-tool-calling (FastAPI, tool-calling loop, session store, /chat). Keep its structure.
- Model: Gemini on Vertex AI (vertex_ai/gemini-3.5-flash-lite, location global).
- python-chess for chess logic; Stockfish on the server (likely needs a Dockerfile for Cloud Run).
- Opening names: the Lichess chess-openings dataset.
- Move frequencies: never call the Lichess explorer at runtime (it needs auth and may block Cloud Run). A local script using LICHESS_TOKEN from .env caches the tree for our openings into a committed JSON file; the app reads only that file.
- Frontend: chessboard.js or chessground plus chess.js, with arrows. No Chess.com or Lichess branding or UI.
