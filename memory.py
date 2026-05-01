"""Memory system — reads project walnuts, Clippy research, and tracks builds."""

import json
from datetime import datetime, timedelta
from pathlib import Path

BOB_DIR = Path.home() / "bob"
OUTPUT_DIR = BOB_DIR / "output"
LOG_PATH = BOB_DIR / "bob.log"
BUILDS_DB = BOB_DIR / "builds.json"

# Project walnuts — Robert's active projects
WALNUTS_DIR = Path.home() / "walnuts"
PROJECTS = ["agent-network", "klaus", "cre-llm"]
WALNUT_FILES = ["now.md", "tasks.md", "log.md"]

# Clippy's research walnuts
CLIPPY_WALNUTS_DIR = Path.home() / "clippy" / "walnuts"


def init():
    """Initialize Bob's directories and files."""
    BOB_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    if not BUILDS_DB.exists():
        BUILDS_DB.write_text("[]")


def read_project_walnuts() -> dict:
    """Read now.md, tasks.md, log.md from all 3 project walnuts."""
    data = {}
    for project in PROJECTS:
        project_dir = WALNUTS_DIR / project
        data[project] = {}
        for fname in WALNUT_FILES:
            path = project_dir / fname
            if path.exists():
                data[project][fname] = path.read_text().strip()
            else:
                data[project][fname] = ""
    return data


def read_clippy_research() -> str:
    """Read last 2000 chars of Clippy's ai-tech.md, finance-geo.md, and cre-market.md."""
    parts = []
    for name in ["ai-tech.md", "finance-geo.md", "cre-market.md"]:
        path = CLIPPY_WALNUTS_DIR / name
        if path.exists():
            content = path.read_text().strip()
            parts.append(f"## Clippy: {name}\n{content[-2000:]}")
    return "\n\n".join(parts)


def extract_open_tasks(walnuts: dict) -> list:
    """Extract all lines starting with '- [ ]' from tasks.md across all projects."""
    tasks = []
    for project, files in walnuts.items():
        tasks_content = files.get("tasks.md", "")
        for line in tasks_content.split("\n"):
            stripped = line.strip()
            if stripped.startswith("- [ ]"):
                task_text = stripped[5:].strip()
                if task_text:
                    tasks.append({
                        "project": project,
                        "text": task_text,
                        "raw": stripped,
                    })
    return tasks


def log_build(date: str, task: dict, slug: str, output_path: str, success: bool, note: str = ""):
    """Log a build attempt to bob.log and builds.json."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    log_line = (
        f"[{timestamp}] {'SUCCESS' if success else 'SKIP'} | "
        f"{task['project']} | {task['text'][:80]} | {output_path} | {note}\n"
    )
    with open(LOG_PATH, "a") as f:
        f.write(log_line)

    # Append to builds.json
    builds = load_builds()
    builds.append({
        "date": date,
        "timestamp": timestamp,
        "project": task["project"],
        "task": task["text"],
        "slug": slug,
        "output_path": output_path,
        "success": success,
        "note": note,
    })
    BUILDS_DB.write_text(json.dumps(builds, indent=2))


def log_skip(reason: str, considered: list):
    """Log when Bob skips building (nothing worth building)."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    tasks_str = "; ".join(f"{t['project']}: {t['text'][:50]}" for t in considered[:5])
    log_line = f"[{timestamp}] SKIP | {reason} | Considered: {tasks_str}\n"
    with open(LOG_PATH, "a") as f:
        f.write(log_line)


def load_builds() -> list:
    """Load all builds from builds.json."""
    if BUILDS_DB.exists():
        try:
            return json.loads(BUILDS_DB.read_text())
        except (json.JSONDecodeError, ValueError):
            return []
    return []


def get_latest_build() -> dict | None:
    """Get the most recent successful build."""
    builds = load_builds()
    successful = [b for b in builds if b.get("success")]
    return successful[-1] if successful else None


def get_recent_build_tasks(days: int = 7) -> list:
    """Get task texts from recent builds to avoid rebuilding."""
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    builds = load_builds()
    return [b["task"] for b in builds if b.get("date", "") >= cutoff]
