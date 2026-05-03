"""Telegram bot — sends build notifications, handles APPROVE/DECLINE/STATUS commands."""

import logging
import os
import threading
import time

from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

import agent
import memory

log = logging.getLogger("bob.telegram")

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
MAX_MSG_LEN = 4096

# Polling state — controls whether the bot actively polls for approval responses
_polling_for_approval = threading.Event()


def send_message(text: str):
    """Send a message to the configured Telegram chat (sync, for scheduler use).

    Defensive: catches all exceptions internally and logs a warning rather
    than propagating. Telegram is an opportunistic delivery channel, never
    a critical-path dependency. A failed send must not block Darwin
    ingestion or invalidate the on-disk proposal record — same property
    darwin_hook preserves on its side.

    Generous timeouts (read=30s, connect=10s, write=30s) replace python-
    telegram-bot's 5s default, which trips on routine network slowness with
    multi-KB messages. Surfaced 2026-05-02 02:00 when a transient slow
    patch timed out the proposal send and short-circuited the Darwin hook
    in scheduler.py — losing both the Telegram delivery and the Darwin
    ingestion for one weekly proposal.
    """
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        log.warning("Telegram not configured, printing to console instead")
        print(text)
        return

    import asyncio
    from telegram import Bot
    from telegram.request import HTTPXRequest

    async def _send():
        request = HTTPXRequest(
            read_timeout=30, connect_timeout=10, write_timeout=30
        )
        bot = Bot(token=TELEGRAM_TOKEN, request=request)
        for i in range(0, len(text), MAX_MSG_LEN):
            chunk = text[i : i + MAX_MSG_LEN]
            await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=chunk)

    try:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(_send())
        except RuntimeError:
            asyncio.run(_send())
    except Exception as exc:
        log.warning("Telegram send failed (non-fatal): %s", exc)


def notify_proposal_sent():
    """Signal that a proposal was sent and we should poll for approval."""
    _polling_for_approval.set()


def notify_approval_handled():
    """Signal that approval/decline was handled — stop polling until next proposal."""
    _polling_for_approval.clear()


# ── Command handlers ─────────────────────────────────────────────────────────

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle /start command."""
    await update.message.reply_text(
        "🔬 Bob the Inventor online.\n\n"
        "Commands:\n"
        "/build — Trigger a proposal now\n"
        "/latest — Last build summary\n"
        "/builds — List recent builds\n"
        "APPROVE — Build the pending proposal\n"
        "DECLINE — Skip the pending proposal\n"
        "STATUS — Show recent proposals"
    )


async def cmd_build(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Manually trigger proposal generation."""
    await update.message.reply_text("🔬 Running invention pipeline...")
    result = agent.run_proposal()
    for i in range(0, len(result["message"]), MAX_MSG_LEN):
        await update.message.reply_text(result["message"][i : i + MAX_MSG_LEN])
    if result["status"] == "proposed":
        notify_proposal_sent()


async def cmd_latest(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show last build."""
    build = memory.get_latest_build()
    if not build:
        await update.message.reply_text("🔬 No builds yet.")
        return
    msg = (
        f"🔬 Last build: {build['date']}\n"
        f"Task: {build['task']}\n"
        f"Project: {build['project']}\n"
        f"Path: {build['output_path']}"
    )
    await update.message.reply_text(msg)


async def cmd_builds(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """List recent builds."""
    builds = memory.load_builds()
    if not builds:
        await update.message.reply_text("🔬 No builds yet.")
        return

    lines = ["🔬 Bob | Recent Builds\n"]
    for b in builds[-10:]:
        status = "✓" if b.get("success") else "✗"
        lines.append(f"{status} {b['date']} | {b['project']} | {b['task'][:50]}")
    await update.message.reply_text("\n".join(lines))


# ── APPROVE / DECLINE / STATUS handlers ──────────────────────────────────────

async def handle_approve(update: Update):
    """Handle APPROVE command — build the most recent pending proposal."""
    proposal = agent.load_latest_pending_proposal()
    if not proposal:
        await update.message.reply_text("No pending proposal to approve.")
        return

    name = proposal["invention_name"]
    await update.message.reply_text(f"🔨 Bob is building {name}. Stand by...")

    try:
        result = agent.build_from_proposal(proposal)
        output_dir = result["output_dir"]
        n = result["num_files"]
        await update.message.reply_text(
            f"✅ {name} is built. {n} files saved to {output_dir}/"
        )
    except Exception as e:
        log.error(f"Build failed: {e}")
        await update.message.reply_text(f"❌ Build failed: {e}")

    notify_approval_handled()


async def handle_decline(update: Update):
    """Handle DECLINE command — decline the most recent pending proposal."""
    proposal = agent.load_latest_pending_proposal()
    if not proposal:
        await update.message.reply_text("No pending proposal to decline.")
        return

    name = proposal["invention_name"]
    agent.update_proposal_status(proposal, "declined")
    agent.append_declined(name)
    await update.message.reply_text("👍 Declined. See you next Saturday.")
    notify_approval_handled()


async def handle_status(update: Update):
    """Handle STATUS command — show last 3 proposals."""
    proposals = agent.load_recent_proposals(3)
    if not proposals:
        await update.message.reply_text("No proposals yet.")
        return

    status_icons = {"pending": "⏳", "built": "✅", "declined": "❌"}
    lines = ["🔬 Bob | Recent Proposals\n"]
    for p in proposals:
        icon = status_icons.get(p["status"], "?")
        lines.append(f"{icon} {p['date']} | {p['invention_name']} | {p['status']}")
    await update.message.reply_text("\n".join(lines))


# ── Message router ───────────────────────────────────────────────────────────

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Route plain text messages — APPROVE/DECLINE/STATUS or general chat."""
    # Only accept commands from the configured chat
    if str(update.effective_chat.id) != str(TELEGRAM_CHAT_ID):
        return

    text = update.message.text.strip().upper()

    if text == "APPROVE":
        await handle_approve(update)
    elif text == "DECLINE":
        await handle_decline(update)
    elif text == "STATUS":
        await handle_status(update)
    else:
        await handle_chat(update, context)


async def handle_chat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle plain text as chat with Bob."""
    import anthropic

    question = update.message.text
    await update.message.reply_text("🔬 Thinking...")

    bob_client = anthropic.Anthropic()
    response = bob_client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1024,
        system=(
            "You are Bob the Inventor, a mad-scientist AI agent on Robert's Raspberry Pi. "
            "You read research, find patterns, and invent things nobody asked for. "
            "You're direct, curious, slightly unhinged in the best way. "
            "\"I'm Bob. I invent things. What's on your mind?\""
        ),
        messages=[{"role": "user", "content": question}],
    )
    text = "".join(b.text for b in response.content if hasattr(b, "text"))
    for i in range(0, len(text), MAX_MSG_LEN):
        await update.message.reply_text(text[i : i + MAX_MSG_LEN])


# ── Bot startup ──────────────────────────────────────────────────────────────

def start_bot():
    """Start the Telegram bot (blocking). Handles commands + APPROVE/DECLINE/STATUS."""
    if not TELEGRAM_TOKEN:
        log.warning("TELEGRAM_TOKEN not set, bot not started")
        return

    app = Application.builder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("build", cmd_build))
    app.add_handler(CommandHandler("latest", cmd_latest))
    app.add_handler(CommandHandler("builds", cmd_builds))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    log.info("Telegram bot starting")
    app.run_polling(poll_interval=10.0)
