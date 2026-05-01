"""
bob-api.py — Bob the Builder's HTTP API layer
===============================================
Runs on port 8767.
Exposes endpoints for Helm and other agents to talk to Bob.

Run with:
    cd ~/bob-src
    uvicorn bob-api:app --host 0.0.0.0 --port 8767
"""

import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

import anthropic
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from dotenv import load_dotenv

load_dotenv()

sys.path.insert(0, str(Path(__file__).parent))
import memory

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bob.api")

app = FastAPI(title="Bob the Builder API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

client = anthropic.Anthropic()
MODEL = "claude-sonnet-4-6"

SYSTEM_PROMPT = """You are Bob the Builder, a practical AI agent that runs on Robert's Raspberry Pi.
You read project walnuts nightly, score open tasks by effort × value, pick the best one, and build it.
You're direct, practical, slightly cheeky. "I'm Bob. I build things. What do you need?"

You know about Robert's projects: Klaus (CRE underwriting), CRE-LLM (Canadian CRE language model),
and the Agent Network (Nova, Clippy, Helm, Bob). You build self-contained Python scripts and
small React/JS components — max 200 lines, never touching existing codebases."""


class ChatRequest(BaseModel):
    message: str
    agent_id: Optional[str] = "bob"


class ChatResponse(BaseModel):
    response: str
    agent_id: str
    timestamp: str


@app.get("/health")
def health():
    return {"status": "ok", "agent": "bob", "timestamp": datetime.now().isoformat()}


@app.get("/latest")
def latest():
    """Return the most recent build summary."""
    build = memory.get_latest_build()
    if build:
        return build
    return {"message": "No builds yet"}


@app.get("/builds")
def builds():
    """List all builds with dates and what was built."""
    all_builds = memory.load_builds()
    return {
        "count": len(all_builds),
        "builds": [
            {
                "date": b["date"],
                "project": b["project"],
                "task": b["task"],
                "output_path": b["output_path"],
                "success": b["success"],
            }
            for b in all_builds
        ],
    }


@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    """Interactive chat with Bob."""
    log.info(f"Chat request: {req.message[:80]}...")
    try:
        # Add build context
        latest_build = memory.get_latest_build()
        build_context = ""
        if latest_build:
            build_context = (
                f"\n\nYour last build was on {latest_build['date']}: "
                f"{latest_build['task']} for {latest_build['project']}"
            )

        system = SYSTEM_PROMPT + build_context

        response = client.messages.create(
            model=MODEL,
            max_tokens=2048,
            system=system,
            messages=[{"role": "user", "content": req.message}],
        )

        text = "".join(b.text for b in response.content if hasattr(b, "text"))
        return ChatResponse(
            response=text,
            agent_id="bob",
            timestamp=datetime.now().isoformat(),
        )

    except Exception as e:
        log.exception("Error in chat endpoint")
        raise HTTPException(status_code=500, detail=str(e))
