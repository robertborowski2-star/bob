# Bob the Inventor

AI invention agent. Runs weekly on RaspPI alongside Clippy. Reads Robert's project walnuts and Clippy's recent research, scores open tasks by effort × value, picks the best one, proposes an invention, and Telegrams Robert. On a separate manual trigger (`--build`), takes the most recent pending proposal and writes self-contained code.

## How it works

**Phase 1 — Saturday 02:00 (scheduled):**

1. Reads `now.md`, `tasks.md`, `log.md` from `~/walnuts/{agent-network,klaus,cre-llm}/` (project walnuts).
2. Reads last 2 KB tails of `ai-tech.md`, `finance-geo.md`, `cre-market.md` from `~/clippy/walnuts/` (Clippy's research output).
3. Scores each `- [ ]` task across all three project walnuts: `bob_score = value / effort`.
4. Picks the highest-scoring buildable task and asks Anthropic to propose how to build it.
5. Telegrams the proposal to Robert. POSTs the proposal to Darwin (fire-and-forget; see Darwin integration below).

**Phase 2 — manual trigger (`python main.py --build`):**

1. Loads the most recent pending proposal.
2. Generates clean, self-contained code (max 200 lines per file).
3. Saves the artifacts to `~/bob/output/YYYY-MM-DD-{task-slug}/`.
4. Logs the build to `~/bob/bob.log` and `~/bob/builds.json`.

## Setup on RaspPI

Bob runs as a dedicated `bob` system user, deployed to `/home/bob/bob-src/`. The installer creates the user, builds a venv, sets ACLs so Bob can read Clippy's walnuts at `/home/clippy/walnuts/` and `/home/clippy/clippy/walnuts/`, creates symlinks in `/home/bob/` so Bob's existing `Path.home()` references resolve to the shared locations, and installs the systemd unit.

From a checkout of this repo on the Pi (or after rsync'ing from your Mac):

```bash
bash setup_bob.sh
```

The installer is idempotent. After it completes, fill in `/home/bob/bob-src/.env` with secrets, then start the service:

```bash
sudo -u bob $EDITOR /home/bob/bob-src/.env
sudo systemctl start bob.service
sudo journalctl -u bob.service -f
```

## Running

```bash
# Service (scheduler only, no interactive bot)
sudo systemctl {start|stop|restart|status} bob.service

# Manual proposal generation (run once and exit) — useful for smoke tests
sudo -u bob /home/bob/bob-src/venv/bin/python /home/bob/bob-src/main.py --run build

# Manual build from most recent pending proposal
sudo -u bob /home/bob/bob-src/venv/bin/python /home/bob/bob-src/main.py --build
```

## Darwin integration

If `DARWIN_INGEST_URL` and `DARWIN_API_KEY` are both set in `.env`, every Phase 1 proposal is also POSTed to Darwin's `/ingest` endpoint as `source='agent'` (weight 0.7 per Darwin's source-weights table). The hook chunks on `## ` level-2 headings so each proposal section becomes its own ingestion in Darwin's graph rather than a single 5–10 KB blob that would be truncated by `encode.py`'s 4 KB extraction window.

The hook is **fire-and-forget**: a Darwin outage never breaks Bob's Telegram delivery or proposal record. If either env var is empty, the hook is a silent no-op and Bob runs unchanged. See [darwin_hook.py](darwin_hook.py).

The hook fires only when `result["status"] == "proposed"` — the "nothing to propose this week" case is not ingested, since it has no content worth surfacing in the graph.

## File structure

```
bob-src/              # Source code (deployed to /home/bob/bob-src/)
  agent.py            # Scoring + code generation logic
  memory.py           # Walnut reading + build log
  scheduler.py        # Saturday 02:00 proposal job
  darwin_hook.py      # Fire-and-forget POST to Darwin's /ingest
  main.py             # Entry point
  telegram_bot.py     # Send proposal notifications
  bob-api.py          # FastAPI on port 8767 (currently dormant)
  setup_bob.sh        # Idempotent installer for RaspPI

~/bob/                # Runtime data on Pi (= /home/bob/bob/ as the bob user)
  output/             # Built artifacts (one dir per build)
  bob.log             # Append-only build log
  builds.json         # Build history (read by bob-api.py)

~/walnuts/            # Symlink → /home/clippy/walnuts/   (project walnuts)
~/clippy/             # Symlink → /home/clippy/clippy/    (so ~/clippy/walnuts → /home/clippy/clippy/walnuts/)
```

## Guardrails

- Max 200 lines of code per output file
- Only self-contained scripts — never modifies existing codebases
- Always includes a README.md with each build
- Logs every build attempt to `~/bob/bob.log`
- Darwin integration is opportunistic, never blocking
- Bob runs as its own system user, isolated from Clippy — a Bob crash cannot affect Clippy state

## API Endpoints (bob-api.py — currently dormant)

- `GET /health` — ping
- `GET /latest` — last build summary
- `GET /builds` — list all builds
- `POST /chat` — chat with Bob (`{"message": "what are you thinking of building?"}`)

The API isn't currently run as a systemd unit. To enable, add a separate `bob-api.service` modeled on the main `bob.service` but invoking `uvicorn bob-api:app --host 0.0.0.0 --port 8767`.
