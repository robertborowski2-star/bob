"""Scheduler — Saturday 2am proposal generation using APScheduler."""

import logging
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

import agent
import darwin_hook
import telegram_bot

log = logging.getLogger("bob.scheduler")


def run_proposal():
    """Saturday 2:00am — read research, find patterns, propose an invention."""
    log.info("Starting weekly proposal job")
    try:
        result = agent.run_proposal()
        telegram_bot.send_message(result["message"])

        if result["status"] == "proposed":
            log.info(f"Proposed: {result.get('invention_name', 'unknown')}")
            telegram_bot.notify_proposal_sent()
            # Darwin ingestion is fire-and-forget; gated on status='proposed'
            # so the "nothing to propose this week" case doesn't pollute the
            # graph with non-content. No-op if Darwin env vars are unset.
            darwin_hook.post_findings("bob-proposals", result["message"])
        else:
            log.info("Nothing to propose this week")

    except Exception as e:
        log.error(f"Proposal generation failed: {e}")
        telegram_bot.send_message(f"🔬 Bob | ERROR | Proposal failed: {e}")


def start() -> BackgroundScheduler:
    """Start the scheduler with the weekly proposal job."""
    sched = BackgroundScheduler()

    sched.add_job(
        run_proposal,
        CronTrigger(day_of_week="sat", hour=2, minute=0),
        id="weekly_proposal",
        name="Weekly Proposal",
        misfire_grace_time=7200,
    )

    sched.start()
    log.info("Scheduler started — weekly proposal Saturday 02:00")
    return sched
