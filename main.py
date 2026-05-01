"""Bob the Inventor — AI invention agent. Entry point."""

import argparse
import logging
import signal
import sys
import time

from dotenv import load_dotenv

load_dotenv()

import agent
import memory
import scheduler
import telegram_bot

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(memory.LOG_PATH),
    ],
)
log = logging.getLogger("bob")


def main():
    parser = argparse.ArgumentParser(description="Bob the Inventor — AI Invention Agent")
    parser.add_argument("--no-bot", action="store_true", help="Run scheduler only, no Telegram bot")
    parser.add_argument("--run", choices=["build"], help="Run Phase 1 (proposal generation) and exit")
    parser.add_argument("--build", action="store_true", help="Run Phase 2 (build) on most recent pending proposal")
    args = parser.parse_args()

    memory.init()
    log.info("Bob the Inventor initialized")

    # --build: Phase 2 — build from most recent pending proposal
    if args.build:
        proposal = agent.load_latest_pending_proposal()
        if not proposal:
            log.error("No pending proposal found")
            print("No pending proposal found. Run --run build first.")
            return
        name = proposal["invention_name"]
        log.info(f"Building from proposal: {name}")
        print(f"🔨 Building {name}...")
        result = agent.build_from_proposal(proposal)
        print(f"✅ {name} built. {result['num_files']} files saved to {result['output_dir']}/")
        return

    # --run build: Phase 1 — generate proposal
    if args.run:
        log.info("Running manual proposal generation")
        scheduler.run_proposal()
        return

    # Default: start scheduler + optional Telegram bot
    sched = scheduler.start()

    def shutdown(signum, frame):
        log.info("Shutting down...")
        sched.shutdown()
        sys.exit(0)

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    if args.no_bot:
        log.info("Running in scheduler-only mode")
        try:
            while True:
                time.sleep(60)
        except (KeyboardInterrupt, SystemExit):
            sched.shutdown()
    else:
        log.info("Starting Telegram bot")
        telegram_bot.start_bot()


if __name__ == "__main__":
    main()
