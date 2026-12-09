import json
import os
import time
import threading
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import litellm
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import coach
from engine import close_engine, evaluate
from tools import TOOLS, run_tool

# ---------------------------------------------------------------------------
# Logging (appends to logs/analyze.jsonl; gitignored)
# ---------------------------------------------------------------------------

_LOG_PATH = Path(__file__).parent / "logs" / "analyze.jsonl"
_log_lock = threading.Lock()


def _log_analyze(entry: dict) -> None:
    _LOG_PATH.parent.mkdir(exist_ok=True)
    with _log_lock:
        with open(_LOG_PATH, "a") as f:
            f.write(json.dumps(entry) + "\n")

# --- Config ---

SYSTEM_PROMPT = (
    "You are a helpful assistant. When a question depends on the weather or "
    "outdoor conditions, call get_weather first, then answer in a sentence."
)
MAX_TOOL_ROUNDS = 5

# --- The Harness ---


def run_agent(messages: list[dict]) -> tuple[str, list[dict]]:
    """Complete until the model answers without asking for a tool.

    Returns the final text and a record of every tool call made along the way.
    """
    tool_calls = []

    for _ in range(MAX_TOOL_ROUNDS):
        reply = litellm.completion(
            model="vertex_ai/gemini-3.5-flash-lite",
            vertex_location="global",
            messages=messages,
            tools=TOOLS,
        ).choices[0].message

        # Append assistant's reply (text, tool calls, or both) to the context.
        # model_dump() keeps it a plain dict: the raw object carries provider-specific
        # fields that trip Pydantic when LiteLLM re-serializes it next round.
        messages += [reply.model_dump()]

        if not reply.tool_calls:
            return reply.content, tool_calls

        # The harness, not the model, runs each tool and appends the result
        for call in reply.tool_calls:
            args = json.loads(call.function.arguments)
            result = run_tool(call.function.name, args)
            tool_calls += [{"name": call.function.name, "args": args, "result": result}]

            messages += [{"role": "tool", "tool_call_id": call.id, "content": result}]

    return "Sorry, I hit my tool-call limit before finishing.", tool_calls


# --- Session Store ---

# session_id -> list of messages. In-memory, single process.
sessions: dict[str, list] = {}

# ---------------------------------------------------------------------------
# Rate limiting — sliding window (in-memory, per Cloud Run instance)
# ---------------------------------------------------------------------------

SESSION_HOUR_LIMIT = 60      # max /analyze calls per session per hour
GLOBAL_HOUR_LIMIT  = 1000    # max /analyze calls across all sessions per hour
_RATE_WINDOW       = 3600.0  # seconds

_rate_lock      = threading.Lock()
_session_window: dict[str, list] = defaultdict(list)
_global_window:  list[float]     = []


def _check_and_record(session_id: str) -> Optional[str]:
    """Return an error message string if rate-limited, else None and record the call."""
    now    = time.time()
    cutoff = now - _RATE_WINDOW
    with _rate_lock:
        # Evict expired timestamps
        _global_window[:] = [t for t in _global_window if t > cutoff]
        _session_window[session_id] = [t for t in _session_window[session_id] if t > cutoff]
        if len(_global_window) >= GLOBAL_HOUR_LIMIT:
            return "The coach is busy — too many players are practicing. Try again in a few minutes."
        if len(_session_window[session_id]) >= SESSION_HOUR_LIMIT:
            return (
                f"You've used all {SESSION_HOUR_LIMIT} coaching notes for this hour. "
                "Come back soon!"
            )
        _global_window.append(now)
        _session_window[session_id].append(now)
        return None

# --- FastAPI App ---

@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    close_engine()


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None


class ChatResponse(BaseModel):
    response: str
    session_id: str
    tool_calls: list[dict]


@app.get("/stats")
def stats():
    """Summarise logs/analyze.jsonl for the risk/eval section of the design doc."""
    if not _LOG_PATH.exists():
        return {"total_requests": 0}
    lines = [json.loads(l) for l in _LOG_PATH.read_text().splitlines() if l.strip()]
    n = len(lines)
    if n == 0:
        return {"total_requests": 0}
    return {
        "total_requests":          n,
        "pct_guardrail_violations": round(sum(1 for l in lines if len(l["meta"]["guardrail_violations"]) > 0) / n * 100, 1),
        "pct_critic_rejections":   round(sum(1 for l in lines if not l["meta"]["critic_approved_first_try"]) / n * 100, 1),
        "pct_fallback":            round(sum(1 for l in lines if l["meta"]["used_fallback"]) / n * 100, 1),
        "avg_latency_ms":          round(sum(l["meta"]["latency_ms"] for l in lines) / n),
        "avg_tokens":              round(sum(l["meta"]["tokens"] for l in lines) / n),
    }


@app.get("/health")
def health():
    STARTING_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
    try:
        result = evaluate(STARTING_FEN)
        return {"ok": True, "stockfish": result}
    except Exception as e:
        return {"ok": False, "stockfish": None, "error": str(e)}


@app.get("/")
def index():
    return FileResponse(Path(__file__).parent / "index.html")


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest):
    # Get or create the session
    session_id = request.session_id or str(uuid.uuid4())
    if session_id not in sessions:
        sessions[session_id] = [{"role": "system", "content": SYSTEM_PROMPT}]

    # Append user's message to the context
    sessions[session_id] += [{"role": "user", "content": request.message}]

    try:
        response, tool_calls = run_agent(sessions[session_id])
    except Exception as e:
        # Auth, billing, a model that is not running: show it in the chat, not as a 500.
        response, tool_calls = f"Model call failed: {type(e).__name__}: {str(e)[:300]}", []

    return ChatResponse(response=response, session_id=session_id, tool_calls=tool_calls)


@app.post("/clear")
def clear(session_id: str | None = None):
    sessions.pop(session_id, None)
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# /analyze  — the main coaching pipeline
# ---------------------------------------------------------------------------

class AnalyzeRequest(BaseModel):
    session_id: str | None = None
    opening_id: str
    user_color: str          # "white" or "black"
    fen_before: str
    move_uci: str
    mode: str = "both"       # "both" or "sparring"


@app.get("/opening/{opening_id}")
def get_opening(opening_id: str):
    """Return opening summary and defining moves for the frontend info card."""
    info = coach.get_opening_info(opening_id)
    if info is None:
        raise HTTPException(status_code=404, detail=f"Unknown opening: {opening_id}")
    return info


@app.post("/analyze")
def analyze(request: AnalyzeRequest):
    sid      = request.session_id or "anonymous"
    rate_msg = _check_and_record(sid)
    if rate_msg:
        raise HTTPException(status_code=429, detail=rate_msg)

    try:
        result = coach.analyze(
            request.opening_id,
            request.user_color,
            request.fen_before,
            request.move_uci,
            request.mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    _log_analyze({"opening": result["opening"], "move": result["move"], "meta": result["meta"]})
    return result


# ---------------------------------------------------------------------------
# /sparring_move  — book-weighted or Stockfish fallback
# ---------------------------------------------------------------------------

class SparringRequest(BaseModel):
    fen: str


@app.post("/sparring_move")
def sparring_move(request: SparringRequest):
    return coach.sparring_reply(request.fen)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
