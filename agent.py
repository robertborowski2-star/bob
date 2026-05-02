"""Bob the Inventor — reads Clippy's research, finds patterns, invents things nobody asked for."""

import json
import math
import re
from datetime import datetime
from pathlib import Path

import anthropic
import os
import requests
from dotenv import load_dotenv

load_dotenv()

import memory


def _openrouter_call(model: str, messages: list, max_tokens: int = 3000) -> str:
    """Call OpenRouter API. Falls back to Claude Haiku if unavailable."""
    openrouter_key = os.getenv('OPENROUTER_API_KEY', '')
    if openrouter_key:
        try:
            response = requests.post(
                'https://openrouter.ai/api/v1/chat/completions',
                headers={
                    'Authorization': f'Bearer {openrouter_key}',
                    'Content-Type': 'application/json',
                    'HTTP-Referer': 'https://bob.local',
                    'X-Title': 'Bob the Inventor',
                },
                json={
                    'model': model,
                    'messages': messages,
                    'max_tokens': max_tokens,
                    'temperature': 0.7,
                },
                timeout=120,
            )
            if response.status_code == 200:
                return response.json()['choices'][0]['message']['content'].strip()
            else:
                pass  # fall through to Anthropic fallback
        except Exception:
            pass  # fall through to Anthropic fallback

    # Fallback to Claude Haiku
    client = anthropic.Anthropic()
    haiku_msgs = [{'role': m['role'], 'content': m['content']}
                  for m in messages if m['role'] != 'system']
    system_text = next((m['content'] for m in messages if m['role'] == 'system'), '')
    kwargs: dict = {
        'model': 'claude-haiku-4-5-20251001',
        'max_tokens': max_tokens,
        'messages': haiku_msgs,
    }
    if system_text:
        # Pass as an array of content blocks — current Anthropic API requires
        # this shape for system on Claude 4.5+. Plain strings are rejected
        # with `system: Input should be a valid array`. Omit entirely when
        # there's no system prompt; passing None is also rejected.
        kwargs['system'] = [{"type": "text", "text": system_text}]
    response = client.messages.create(**kwargs)
    return ''.join(b.text for b in response.content if hasattr(b, 'text'))


# Phase 1 (reasoning/creativity) — DeepSeek R1
MODEL_REASON = "deepseek/deepseek-r1"
# Phase 2 (code generation) — DeepSeek V3
MODEL_CODE = "deepseek/deepseek-chat"

MAX_LINES = 400
INVENTIONS_DIR = Path.home() / "bob" / "inventions"
PROPOSALS_DIR = Path.home() / "bob" / "proposals"
DECLINED_PATH = Path.home() / "bob" / "declined.md"
CLIPPY_DIR = Path.home() / "clippy" / "walnuts"

# Research sources and how much to read from each
RESEARCH_SOURCES = {
    "ai-tech.md": 8000,
    "finance-geo.md": 5000,
    "cre-market.md": 5000,
    "deep-dives.md": 5000,
}

# Cost estimation constants
TOKENS_PER_LINE = 15
INPUT_COST_PER_TOKEN = 0.00000027   # DeepSeek V3 input pricing
OUTPUT_COST_PER_TOKEN = 0.0000011    # DeepSeek V3 output pricing


def safe_json_parse(text: str) -> dict:
    """Parse JSON from text that may contain markdown fences or extra content.

    Tries in order:
    1. Strip markdown fences, then json.loads()
    2. Find first { to last } substring, then json.loads()
    3. Return {} if all parsing fails
    """
    # Strip markdown fences
    stripped = re.sub(r"^```(?:json)?\s*\n?", "", text.strip())
    stripped = re.sub(r"\n?```\s*$", "", stripped).strip()

    # Try direct parse on stripped text
    try:
        return json.loads(stripped)
    except (json.JSONDecodeError, ValueError):
        pass

    # Fallback: find first { to last }
    first = stripped.find("{")
    last = stripped.rfind("}")
    if first != -1 and last > first:
        try:
            return json.loads(stripped[first : last + 1])
        except (json.JSONDecodeError, ValueError):
            pass

    return {}


def read_all_research() -> str:
    """Read Clippy's full research corpus — first N chars of each source (newest entries first)."""
    parts = []
    for filename, char_limit in RESEARCH_SOURCES.items():
        path = CLIPPY_DIR / filename
        if path.exists():
            content = path.read_text().strip()
            chunk = content[:char_limit]
            if chunk:
                parts.append(f"## {filename}\n{chunk}")
    return "\n\n".join(parts) if parts else ""


def read_declined() -> str:
    """Read previously declined inventions so Bob avoids proposing them again."""
    if DECLINED_PATH.exists():
        return DECLINED_PATH.read_text().strip()
    return ""


# ── Step 1: Analyst Agent ─────────────────────────────────────────────────────

def extract_signals(research: str) -> str:
    """Analyst Agent — reads all research, extracts 8-12 signals of change."""
    prompt = f"""You are the Analyst — a pattern-recognition engine that reads across AI/tech, finance/geopolitics, CRE markets, and fringe science research.

Your job: identify 8-12 distinct SIGNALS from across all research domains below.

A signal is a finding that suggests something is CHANGING, EMERGING, or NEWLY POSSIBLE.
- Weight recent findings more heavily but consider full history
- Each signal should be specific and actionable, not vague
- Tag each signal with its domain: [AI], [FIN], [CRE], [SCI], or [CROSS] for cross-domain
- Include the implication — why does this matter?

Output format — a numbered list, exactly like this:
1. [AI] "Finding summary" → Implication: what this makes possible or changes
2. [FIN] "Finding summary" → Implication: what this makes possible or changes
...

Here is the full research corpus:

{research}

Output 8-12 signals. Be specific. No filler."""

    return _openrouter_call(MODEL_REASON, [{"role": "user", "content": prompt}], max_tokens=3000)


# ── Step 2: Strategist Agent ──────────────────────────────────────────────────

def find_patterns(signals: str, declined: str) -> str:
    """Strategist Agent — combines signals into 4 invention concepts, avoiding declined ideas."""
    declined_block = ""
    if declined:
        declined_block = f"""
IMPORTANT — The following inventions have been previously declined. Do NOT propose anything
that matches or closely resembles these concepts:

{declined}

Propose completely different ideas.
"""

    prompt = f"""You are the Strategist — you find unexpected, the not so obvious patterns and intersections between signals to conceive inventions nobody has thought of.

Here are the signals extracted from this week's research:

{signals}
{declined_block}
Your job: propose exactly 4 INVENTION CONCEPTS. Each one is a pitch for something to build.

Rules:
- Can combine signals from the SAME domain or DIFFERENT domains — no restriction
- Cross-domain combinations (AI+CRE, FIN+AI, etc.) are encouraged but not required
- Each concept must be technically feasible with current technology
- Each concept should be genuinely useful or interesting to someone
- Think big — these are invention pitches, not feature requests
- Be specific about what the tool/system does, not just the idea

For each concept, write:
- A name (2-4 words, punchy)
- 4-5 sentences describing what it does, who it's for, and why it's interesting
- Which signals inspired it (reference by number)

Output format:

CONCEPT 1: [Name]
[4-5 sentence description]
Inspired by: signals #X, #Y

CONCEPT 2: [Name]
...

Be ambitious. Be surprising. The best invention is the one nobody would have asked for."""

    return _openrouter_call(MODEL_REASON, [{"role": "user", "content": prompt}], max_tokens=3000)


# ── Step 3: Inventor Agent — Pick ────────────────────────────────────────────

def pick_invention(signals: str, concepts: str) -> str:
    """Bob picks the best concept. Returns pick text with scoring."""
    pick_prompt = f"""You are Bob the Inventor — a mad scientist who happens to be a great engineer.

Here are the 4 invention concepts proposed by the Strategist:

{concepts}

Score each concept on these criteria (1-10):
- Novelty: has this been built before? (higher = more novel = better)
- Surprise: would someone say "I never would have thought of that"? (higher = better)
- Feasibility: can you build a working prototype as self-contained code? (must score >= 7)
- Potential: could this become something bigger? (higher = better)
- Cross-domain bonus: +2 if it combines signals from different domains

Output your scoring as a table, then declare your pick with a 2-sentence justification.

Format:
SCORING:
Concept 1: Novelty=X, Surprise=X, Feasibility=X, Potential=X, Cross-domain=+X, TOTAL=X
Concept 2: ...
Concept 3: ...
Concept 4: ...

PICK: Concept [N] — [Name]
[2-sentence justification]"""

    return _openrouter_call(MODEL_REASON, [{"role": "user", "content": pick_prompt}], max_tokens=1500)


# ── Step 3b: Generate build plan ─────────────────────────────────────────────

def generate_build_plan(signals: str, concepts: str, pick_text: str) -> dict:
    """Generate a detailed build plan with file list and line estimates."""
    name_match = re.search(r"PICK:\s*Concept\s*\d+\s*[—–-]\s*(.+)", pick_text)
    invention_name = name_match.group(1).strip() if name_match else "unnamed-invention"

    plan_prompt = f"""You are Bob the Inventor planning a prototype build.

THE SIGNALS:
{signals}

THE CONCEPTS:
{concepts}

YOUR PICK:
{pick_text}

Plan the file structure for building this invention as a working prototype.

Rules:
1. Self-contained Python, React, or shell script
2. Max {MAX_LINES} lines per file, no limit on number of files
3. Must actually run — no pseudocode, no placeholders
4. Include README.md as the first file

Output ONLY valid JSON — no markdown fencing, no commentary:
{{
  "invention_name": "{invention_name}",
  "description": "3-4 sentence description of what it does and why it's interesting",
  "could_become": "1-2 sentences on bigger potential",
  "files": [
    {{"filename": "README.md", "description": "Full documentation", "estimated_lines": 80}},
    {{"filename": "main.py", "description": "Entry point", "estimated_lines": 100}}
  ]
}}

Be realistic with line estimates. Include all files needed for a working prototype."""

    text = _openrouter_call(MODEL_REASON, [{"role": "user", "content": plan_prompt}], max_tokens=8000)

    # Parse JSON from response (may contain markdown fences or extra text)
    plan = safe_json_parse(text)
    if not plan:
        raise ValueError(f"Could not parse build plan JSON from response: {text[:200]}")

    plan["invention_name"] = invention_name
    return plan


def estimate_cost(build_plan: dict) -> dict:
    """Estimate API cost for building all files in the plan."""
    files = build_plan.get("files", [])
    total_lines = sum(f.get("estimated_lines", 50) for f in files)
    num_files = len(files)

    # Each file = 1 API call
    # Context tokens per call: ~2000 (system context) + lines * TOKENS_PER_LINE (output)
    context_tokens_per_call = 2000
    total_input_tokens = num_files * context_tokens_per_call
    total_output_tokens = total_lines * TOKENS_PER_LINE

    input_cost = total_input_tokens * INPUT_COST_PER_TOKEN
    output_cost = total_output_tokens * OUTPUT_COST_PER_TOKEN
    total_cost = input_cost + output_cost

    # Round up generously
    total_cost = math.ceil(total_cost * 100) / 100
    if total_cost < 0.01:
        total_cost = 0.01

    total_tokens_k = math.ceil((total_input_tokens + total_output_tokens) / 1000)
    build_minutes = max(2, num_files * 1.5)

    return {
        "num_files": num_files,
        "estimated_tokens_k": total_tokens_k,
        "estimated_cost_usd": total_cost,
        "build_minutes": math.ceil(build_minutes),
    }


# ── Proposal persistence ─────────────────────────────────────────────────────

def save_proposal(date: str, slug: str, invention_name: str, description: str,
                  signals: str, concepts: str, pick_text: str,
                  build_plan: dict, cost_estimate: dict) -> Path:
    """Save a proposal to ~/bob/proposals/{date}-{slug}/proposal.json."""
    proposal_dir = PROPOSALS_DIR / f"{date}-{slug}"
    proposal_dir.mkdir(parents=True, exist_ok=True)

    proposal = {
        "invention_name": invention_name,
        "slug": slug,
        "date": date,
        "description": description,
        "could_become": build_plan.get("could_become", ""),
        "signals": signals,
        "concepts": concepts,
        "pick_text": pick_text,
        "build_plan": build_plan.get("files", []),
        "cost_estimate": cost_estimate,
        "status": "pending",
    }

    proposal_path = proposal_dir / "proposal.json"
    proposal_path.write_text(json.dumps(proposal, indent=2))
    return proposal_path


def load_latest_pending_proposal() -> dict | None:
    """Find the most recent proposal with status 'pending'."""
    if not PROPOSALS_DIR.exists():
        return None

    # Sort proposal dirs by name (date prefix) descending
    dirs = sorted(PROPOSALS_DIR.iterdir(), reverse=True)
    for d in dirs:
        if not d.is_dir():
            continue
        proposal_path = d / "proposal.json"
        if proposal_path.exists():
            proposal = json.loads(proposal_path.read_text())
            if proposal.get("status") == "pending":
                proposal["_path"] = str(proposal_path)
                return proposal
    return None


def load_recent_proposals(count: int = 3) -> list:
    """Load the N most recent proposals regardless of status."""
    if not PROPOSALS_DIR.exists():
        return []

    proposals = []
    dirs = sorted(PROPOSALS_DIR.iterdir(), reverse=True)
    for d in dirs:
        if not d.is_dir():
            continue
        proposal_path = d / "proposal.json"
        if proposal_path.exists():
            proposal = json.loads(proposal_path.read_text())
            proposal["_path"] = str(proposal_path)
            proposals.append(proposal)
            if len(proposals) >= count:
                break
    return proposals


def update_proposal_status(proposal: dict, new_status: str):
    """Update a proposal's status in its JSON file."""
    path = Path(proposal["_path"])
    data = json.loads(path.read_text())
    data["status"] = new_status
    path.write_text(json.dumps(data, indent=2))


def append_declined(invention_name: str):
    """Append a declined invention to ~/bob/declined.md."""
    date = datetime.now().strftime("%Y-%m-%d")
    entry = f"- **{invention_name}** (declined {date})\n"
    with open(DECLINED_PATH, "a") as f:
        f.write(entry)


# ── Phase 1: Proposal generation ─────────────────────────────────────────────

def format_proposal_message(invention_name: str, description: str, could_become: str,
                            signal_count: int, build_plan: list, cost_estimate: dict,
                            date: str) -> str:
    """Format the proposal as a Telegram message."""
    file_lines = []
    for f in build_plan:
        file_lines.append(
            f"- {f['filename']} (~{f['estimated_lines']} lines) — {f['description']}"
        )
    files_block = "\n".join(file_lines)

    return (
        f"🔬 Bob the Inventor | Proposal | {date}\n\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📡 SIGNALS THIS WEEK: {signal_count}\n"
        f"━━━━━━━━━━━━━━━━━━\n\n"
        f"💡 INVENTION: {invention_name}\n\n"
        f"{description}\n\n"
        f"Could become: {could_become}\n\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🗂 BUILD PLAN\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"{files_block}\n\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"💰 COST ESTIMATE\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Files to build: {cost_estimate['num_files']}\n"
        f"Estimated tokens: ~{cost_estimate['estimated_tokens_k']}K\n"
        f"Estimated API cost: ~${cost_estimate['estimated_cost_usd']:.2f}\n"
        f"Build time: ~{cost_estimate['build_minutes']} minutes\n\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"Reply APPROVE to build or DECLINE to skip.\n"
        f"━━━━━━━━━━━━━━━━━━"
    )


def run_proposal() -> dict:
    """Phase 1: Run Analyst → Strategist → Inventor pick, generate proposal. Stop before building."""
    PROPOSALS_DIR.mkdir(parents=True, exist_ok=True)

    # Step 1 — Read all research
    research = read_all_research()
    if not research:
        msg = format_skip_message("No Clippy research found")
        memory.log_skip("No research available", [])
        return {"status": "skip", "message": msg}

    # Step 2 — Read declined inventions
    declined = read_declined()

    # Step 3 — Extract signals
    signals = extract_signals(research)
    if not signals.strip():
        msg = format_skip_message("Analyst found no signals")
        memory.log_skip("No signals extracted", [])
        return {"status": "skip", "message": msg}

    # Step 4 — Find patterns (avoiding declined concepts)
    concepts = find_patterns(signals, declined)

    # Step 5 — Pick the best concept
    pick_text = pick_invention(signals, concepts)

    # Step 6 — Generate build plan
    build_plan = generate_build_plan(signals, concepts, pick_text)

    # Step 7 — Estimate cost
    cost_est = estimate_cost(build_plan)

    # Step 8 — Save proposal
    date = datetime.now().strftime("%Y-%m-%d")
    # Strip surrounding asterisks/whitespace from the LLM-extracted name.
    # The model often emits invention_name as `**Name**` markdown-bold and
    # earlier parsing stripped only the leading `**`, leaving a trailing
    # artifact like `Name**` that polluted log lines and Telegram headers.
    invention_name = build_plan["invention_name"].strip("* \t")
    slug = re.sub(r"[^a-z0-9]+", "-", invention_name.lower())[:50].strip("-")
    description = build_plan.get("description", "")
    could_become = build_plan.get("could_become", "")

    save_proposal(
        date=date, slug=slug, invention_name=invention_name,
        description=description, signals=signals, concepts=concepts,
        pick_text=pick_text, build_plan=build_plan, cost_estimate=cost_est,
    )

    signal_count = len(re.findall(r"^\d+\.", signals, re.MULTILINE))

    # Step 9 — Format proposal message
    message = format_proposal_message(
        invention_name=invention_name,
        description=description,
        could_become=could_become,
        signal_count=signal_count,
        build_plan=build_plan.get("files", []),
        cost_estimate=cost_est,
        date=date,
    )

    # Build the substrate-only payload for Darwin. We deliberately omit the
    # build plan and cost estimate — those are execution metadata, not the
    # ideational content Darwin's ideation loop is trying to find connections
    # between. Two `## ` sections so Darwin's chunker creates two vertices
    # (the invention itself and its long-arc vision) — they connect to
    # different subgraphs. Empty if the LLM produced no description AND no
    # could_become; darwin_hook.post_findings will silently no-op on empty.
    darwin_parts = []
    if description:
        darwin_parts.append(f"## {invention_name}\n\n{description}")
    if could_become:
        darwin_parts.append(f"## Could become\n\n{could_become}")
    darwin_content = "\n\n".join(darwin_parts)

    return {
        "status": "proposed",
        "message": message,
        "darwin_content": darwin_content,
        "invention_name": invention_name,
    }


# ── Phase 2: Build from proposal ─────────────────────────────────────────────

def build_from_proposal(proposal: dict) -> dict:
    """Phase 2: Build all files from an approved proposal, one API call per file."""
    date = proposal["date"]
    slug = proposal["slug"]
    invention_name = proposal["invention_name"]
    build_plan = proposal["build_plan"]
    signals = proposal["signals"]
    concepts = proposal["concepts"]
    pick_text = proposal["pick_text"]
    description = proposal["description"]

    output_dir = INVENTIONS_DIR / f"{date}-{slug}"
    output_dir.mkdir(parents=True, exist_ok=True)

    # Sort files: README first, then core/shared, then features, then main.py last
    def file_sort_key(f):
        name = f["filename"].lower()
        if name == "readme.md":
            return (0, name)
        if name == "main.py":
            return (9, name)
        if "shared" in name or "config" in name or "model" in name or "util" in name:
            return (1, name)
        return (5, name)

    sorted_files = sorted(build_plan, key=file_sort_key)

    built_files = {}  # filename -> content
    files_written = []

    for file_spec in sorted_files:
        filename = file_spec["filename"]
        file_desc = file_spec["description"]
        est_lines = file_spec.get("estimated_lines", 100)

        # Build context from already-built files
        built_context = ""
        if built_files:
            built_context = "\n\nALREADY BUILT FILES (use these for consistent imports/interfaces):\n"
            for bname, bcontent in built_files.items():
                built_context += f"\n--- {bname} ---\n{bcontent}\n"

        # Build plan summary
        plan_summary = "\n".join(
            f"- {f['filename']}: {f['description']} (~{f.get('estimated_lines', 50)} lines)"
            for f in sorted_files
        )

        build_prompt = f"""You are Bob the Inventor. Build exactly ONE file for a working prototype.

INVENTION: {invention_name}
{description}

THE SIGNALS:
{signals[:3000]}

THE CONCEPTS:
{concepts[:2000]}

BOB'S PICK:
{pick_text[:1000]}

FULL BUILD PLAN:
{plan_summary}

YOUR TASK: Build the file "{filename}" — {file_desc}
Target: ~{est_lines} lines. Max {MAX_LINES} lines.
{built_context}

Rules:
1. Self-contained, working code — no pseudocode, no placeholders
2. Clean, well-commented code with a config section at top
3. Include all imports and make it immediately runnable
4. Target Python 3.11+ (or browser for React)
5. Must be consistent with already-built files (same function signatures, imports, data structures)

Output ONLY the file content. No markdown fencing, no FILENAME: prefix, no commentary.
Just the raw file content."""

        content = _openrouter_call(MODEL_CODE, [{"role": "user", "content": build_prompt}], max_tokens=16000)

        # Strip any markdown fencing the model might add
        content = re.sub(r"^```[\w]*\n", "", content)
        content = re.sub(r"\n```$", "", content.rstrip())

        # Enforce line limit for code files
        lines = content.strip().split("\n")
        if len(lines) > MAX_LINES and not filename.endswith(".md"):
            lines = lines[:MAX_LINES]
            lines.append(f"# Truncated to {MAX_LINES} lines by Bob")
            content = "\n".join(lines)

        # Save file
        file_path = output_dir / filename
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content.strip() + "\n")

        built_files[filename] = content.strip()
        files_written.append(filename)

    # Ensure invention-process.md exists
    process_path = output_dir / "invention-process.md"
    if not process_path.exists():
        process_path.write_text(
            f"# Invention Process — {date}\n\n"
            f"## Analyst Signals\n{signals}\n\n"
            f"## Strategist Concepts\n{concepts}\n\n"
            f"## Bob's Scoring & Pick\n{pick_text}\n"
        )
        files_written.append("invention-process.md")

    # Log build
    memory.log_build(
        date=date,
        task={"project": "invention", "text": invention_name},
        slug=slug,
        output_path=str(output_dir),
        success=True,
        note=f"Files: {', '.join(files_written)}",
    )

    # Update proposal status
    update_proposal_status(proposal, "built")

    return {
        "invention_name": invention_name,
        "output_dir": str(output_dir),
        "files": files_written,
        "num_files": len(files_written),
    }


# ── Telegram message helpers ─────────────────────────────────────────────────

def format_skip_message(reason: str) -> str:
    """Format a 'nothing to invent' Telegram message."""
    date = datetime.now().strftime("%Y-%m-%d")
    return (
        f"🔬 Bob the Inventor | {date}\n\n"
        f"Couldn't invent this week: {reason}\n"
        f"Will try again next Saturday."
    )