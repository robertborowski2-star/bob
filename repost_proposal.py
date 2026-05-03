"""One-off recovery: re-post a saved proposal to Darwin's /ingest endpoint.

Usage:
    python repost_proposal.py <slug-or-date-prefix>

Examples:
    python repost_proposal.py 2026-05-02
    python repost_proposal.py edgeai-arbitrage

Used when scheduler.run_proposal generated and saved a proposal but its
Darwin hook didn't fire — typically because an upstream Telegram timeout
short-circuited the try block in scheduler.py before darwin_hook.post_findings.
The Telegram-defensive fix (2026-05-03) prevents this from recurring; this
script exists to recover proposals lost during the window when the bug was
live.

Reads the saved proposal.json, reconstructs the same darwin_content payload
that agent.run_proposal would have produced (description + could_become as
two `## ` sections, no build_plan or cost_estimate metadata), and posts via
darwin_hook so source_ref naming matches a normal scheduled run.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

import darwin_hook
from memory import BOB_DIR


PROPOSALS_DIR = BOB_DIR / "proposals"


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <slug-or-date-prefix>", file=sys.stderr)
        return 1

    needle = sys.argv[1]
    if not PROPOSALS_DIR.exists():
        print(f"no proposals directory at {PROPOSALS_DIR}", file=sys.stderr)
        return 1

    matches = [d for d in PROPOSALS_DIR.iterdir() if d.is_dir() and needle in d.name]
    if not matches:
        print(f"no proposal directory containing {needle!r} under {PROPOSALS_DIR}",
              file=sys.stderr)
        return 1
    if len(matches) > 1:
        print(f"multiple matches — disambiguate:", file=sys.stderr)
        for m in sorted(matches):
            print(f"  {m.name}", file=sys.stderr)
        return 1

    proposal_dir = matches[0]
    proposal_path = proposal_dir / "proposal.json"
    if not proposal_path.exists():
        print(f"no proposal.json in {proposal_dir}", file=sys.stderr)
        return 1

    p = json.loads(proposal_path.read_text())
    invention_name = p["invention_name"].strip("* \t")
    description = p.get("description", "")
    could_become = p.get("could_become", "")

    parts: list[str] = []
    if description:
        parts.append(f"## {invention_name}\n\n{description}")
    if could_become:
        parts.append(f"## Could become\n\n{could_become}")
    darwin_content = "\n\n".join(parts)

    if not darwin_content:
        print(f"proposal has no description or could_become — nothing to post",
              file=sys.stderr)
        return 1

    print(f"reposting: {invention_name}")
    print(f"  description: {len(description)} chars")
    print(f"  could_become: {len(could_become)} chars")
    print(f"  darwin_content: {len(darwin_content)} chars")
    darwin_hook.post_findings("bob-proposals", darwin_content)
    return 0


if __name__ == "__main__":
    sys.exit(main())
