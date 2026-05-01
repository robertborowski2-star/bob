"""Darwin ingestion hook.

Posts Bob's weekly invention proposals to Darwin's `/ingest` endpoint, fire-
and-forget, chunked on `## ` level-2 headings so each proposal section
becomes one ingestion in Darwin's graph rather than a multi-KB blob that
would be truncated to the first 4 KB by encode.py's subject extraction.

Reads `DARWIN_INGEST_URL` and `DARWIN_API_KEY` from the process environment.
If either is empty the hook is a no-op — Bob can run with the integration
disabled (e.g. during a Darwin outage or in dev). Exceptions are caught and
logged at WARNING level; they never propagate, so a Darwin problem cannot
break Bob's Telegram delivery or proposal writes.

Mirror of Clippy's hook (see ../Clippy/darwin_hook.py); kept as a separate
file rather than a shared module so each agent can ship and fail
independently per the "Clippy and Darwin are designed for independent
failure" principle in CLAUDE.md.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import datetime

import httpx

log = logging.getLogger("bob.darwin_hook")

DARWIN_INGEST_URL = os.getenv("DARWIN_INGEST_URL", "")
DARWIN_API_KEY = os.getenv("DARWIN_API_KEY", "")
SOURCE = "agent"
# Short — we never want a hung Darwin to delay Bob. The hook is opportunistic.
HTTP_TIMEOUT_SEC = 5.0

_SPLIT_PATTERN = re.compile(r"^(?=## )", re.MULTILINE)
_TRAILING_SEPARATOR = re.compile(r"\n+---\s*$")


def _chunk(content: str) -> list[dict]:
    """Split content on `## ` level-2 headings; drop the preamble; dedup by hash."""
    sections = _SPLIT_PATTERN.split(content)
    chunks: list[dict] = []
    seen: set[str] = set()
    for section in sections[1:]:  # drop preamble before first `## `
        body = _TRAILING_SEPARATOR.sub("", section.rstrip()).rstrip()
        if not body:
            continue
        h = hashlib.md5(body.encode("utf-8")).hexdigest()
        first_line = body.split("\n", 1)[0].lstrip("# ").strip()
        chunks.append({
            "content": body,
            "first_line": first_line,
            "hash": h,
            "is_duplicate": h in seen,
        })
        seen.add(h)
    return chunks


def post_findings(walnut_name: str, result: str) -> None:
    """Post a Bob proposal's text to Darwin, chunked on `## ` headings.

    walnut_name: identifier for this stream of content. Bob uses
        'bob-proposals'. Used in source_ref and metadata.
    result: the raw text of the proposal — typically the same text sent to
        Telegram and saved to Bob's local proposal record.

    Fire-and-forget. Returns nothing. Exceptions are caught and logged.
    """
    if not DARWIN_INGEST_URL or not DARWIN_API_KEY:
        log.info("darwin_hook disabled (DARWIN_INGEST_URL or DARWIN_API_KEY unset)")
        return
    if not result or not result.strip():
        return

    chunks = _chunk(result)

    # Defensive fallback — if no `## ` headings exist (a short proposal may be
    # a single prose block), post the whole result as one ingestion. encode.py
    # will truncate to 4 KB but we don't drop the content entirely.
    if not chunks:
        log.info("darwin_hook: no `## ` headings in %s; posting as single chunk", walnut_name)
        body = result.strip()
        chunks = [{
            "content": body,
            "first_line": body.split("\n", 1)[0][:200],
            "hash": hashlib.md5(body.encode("utf-8")).hexdigest(),
            "is_duplicate": False,
        }]

    unique = [c for c in chunks if not c["is_duplicate"]]
    timestamp = datetime.now().strftime("%Y%m%d%H%M")
    posted = errored = 0

    try:
        with httpx.Client(timeout=HTTP_TIMEOUT_SEC) as client:
            for i, c in enumerate(unique, 1):
                source_ref = f"bob:{walnut_name}:{timestamp}#{i}"
                try:
                    r = client.post(
                        DARWIN_INGEST_URL,
                        json={
                            "source": SOURCE,
                            "source_ref": source_ref,
                            "content": c["content"],
                            "metadata": {
                                "walnut": walnut_name,
                                "finding_index": i,
                                "finding_title": c["first_line"][:200],
                                "bob_timestamp": timestamp,
                            },
                        },
                        headers={"X-API-Key": DARWIN_API_KEY},
                    )
                    if r.status_code == 200:
                        posted += 1
                    else:
                        errored += 1
                        log.warning(
                            "darwin_hook: POST %s -> %s: %s",
                            source_ref, r.status_code, r.text[:200],
                        )
                except Exception as exc:
                    errored += 1
                    log.warning("darwin_hook: POST %s error: %s", source_ref, exc)
    except Exception as exc:
        log.warning("darwin_hook: client error in %s post: %s", walnut_name, exc)
        return

    log.info(
        "darwin_hook: %s chunks=%d posted=%d errored=%d",
        walnut_name, len(unique), posted, errored,
    )
