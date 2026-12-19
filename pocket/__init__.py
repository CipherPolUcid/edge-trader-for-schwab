"""Pocket Strategy 0DTE engine (paper-first) built on edge-trader-for-schwab."""
import os
import sys


def launch_argv(demo: bool) -> list[str] | None:
    """What the dashboard starts as the Telegram bot: nothing in demo mode or without Telegram set up."""
    if demo or not (os.environ.get("EDGE_TELEGRAM_TOKEN") and os.environ.get("EDGE_TELEGRAM_CHAT")):
        return None
    return [sys.executable, "-m", "pocket", "bot"]
