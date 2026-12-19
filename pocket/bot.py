"""Telegram commands for the pocket strategy: /status, /scan, /live (then /live confirm), /stop.

Runs as `python -m pocket bot`, and the dashboard starts it with itself. It answers only EDGE_TELEGRAM_CHAT,
ignores messages older than two minutes (a command sent before a restart never fires), and never places an order.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import date
from pathlib import Path

import pandas as pd
import requests

from .config import Cfg
from .journal import Notifier
from .providers import ET, SchwabProvider
from .run import LIVE_DEADLINE, next_trading_day, run_live
from .scanner import card_text, save_watchlist, scan as find_pockets

HELP = "Commands: /status, /scan, /live (then /live confirm), /stop"
COMMANDS = [
    {"command": "status", "description": "Live loop state, watchlist, last live events"},
    {"command": "scan", "description": "Scan the next session and send the watchlist"},
    {"command": "live", "description": "Start the paper live loop: send /live, then /live confirm"},
    {"command": "stop", "description": "Stop the live loop and report its positions"},
]


def set_menu(tok: str, chat_id: str) -> bool:
    """Shows the four commands in the chat's / menu. Telegram keeps them until changed."""
    r = requests.post(f"https://api.telegram.org/bot{tok}/setMyCommands",
                      json={"commands": COMMANDS, "scope": {"type": "chat", "chat_id": chat_id}}, timeout=10)
    return r.status_code == 200 and r.json().get("ok") is True


class Bot:
    def __init__(self, cfg: Cfg, notifier: Notifier, provider=None, live_runner=run_live, now=None):
        self.cfg, self.n, self.provider, self.live_runner = cfg, notifier, provider, live_runner
        self.now = now or (lambda: pd.Timestamp.now(tz=ET))
        self.live: threading.Thread | None = None
        self.stop = threading.Event()

    def on_update(self, update: dict, chat_id: str, max_age_s: int = 120) -> None:
        msg = update.get("message") or {}
        if str((msg.get("chat") or {}).get("id")) != str(chat_id):
            return
        if time.time() - msg.get("date", 0) > max_age_s:
            return
        self.n.send(self.handle(msg.get("text") or ""))

    def handle(self, text: str) -> str:
        cmd = text.strip().lower()
        try:
            if cmd == "/status":
                return self.status()
            if cmd == "/scan":
                return self.scan()
            if cmd == "/live":
                return f"Send /live confirm to start the paper live loop for today. It will not start after {LIVE_DEADLINE} ET."
            if cmd == "/live confirm":
                return self.start_live()
            if cmd == "/stop":
                return self.stop_live()
        except Exception as e:      # the reply carries the error; the bot keeps listening
            return f"error: {e}"
        return HELP

    def _running(self) -> bool:
        return self.live is not None and self.live.is_alive()

    def _watchlist(self, day: date) -> Path:
        return Path(self.cfg.data_dir) / "watchlists" / f"{day}.json"

    def next_session(self) -> date:
        """Today before the deadline on a weekday, otherwise the next trading day."""
        now = self.now()
        if now.weekday() < 5 and now.strftime("%H:%M") < LIVE_DEADLINE:
            return now.date()
        return next_trading_day(now.date())

    def status(self) -> str:
        day = self.now().date()
        journal = Path(self.cfg.data_dir) / "journal" / f"{day}_paper_live.jsonl"
        last = journal.read_text().splitlines()[-3:] if journal.exists() else []
        events = [json.loads(line)["event"] for line in last]
        return (f"live loop: {'running' if self._running() else 'stopped'}\n"
                f"watchlist for {day}: {'yes' if self._watchlist(day).exists() else 'no'}\n"
                f"last live events: {', '.join(events) or 'none today'}")

    def scan(self) -> str:
        day = self.next_session()
        cards = find_pockets(self.provider or SchwabProvider(self.cfg), self.cfg, day)
        save_watchlist(cards, self.cfg, day)
        if not cards:
            return f"No pockets passed the filters for {day}."
        return f"WATCHLIST for {day}\n\n" + "\n\n".join(card_text(c) for c in cards)

    def start_live(self) -> str:
        now = self.now()
        day = now.date()
        if self._running():
            return "The live loop is already running. /stop ends it."
        if now.strftime("%H:%M") >= LIVE_DEADLINE:
            return f"The live loop does not start after {LIVE_DEADLINE} ET."
        if not self._watchlist(day).exists():
            return f"No watchlist for {day}. Send /scan first."
        self.stop = threading.Event()
        self.live = threading.Thread(target=self._run_live, args=(day, self.stop), daemon=True)
        self.live.start()
        return f"Paper live loop started for {day}. No orders leave this computer."

    def _run_live(self, day: date, stop: threading.Event) -> None:
        try:
            self.live_runner(self.cfg, day, notifier=self.n, stop=stop, provider=self.provider)
        except Exception as e:
            self.n.send(f"Live loop stopped with an error: {e}")

    def stop_live(self) -> str:
        if not self._running():
            return "The live loop is not running."
        self.stop.set()
        return "Stopping: the loop finishes now and reports its positions."


def run_bot(cfg: Cfg) -> None:
    import companion.schwab  # noqa: F401  loads .env, as the other pocket commands do
    n = Notifier()
    if not (n.tok and n.chat):
        print("Set EDGE_TELEGRAM_TOKEN and EDGE_TELEGRAM_CHAT in .env first.")
        return
    try:
        print("command menu set:", set_menu(n.tok, n.chat))
    except Exception as e:      # the menu is cosmetic: a failure never stops the bot
        print("could not set command menu:", str(e).replace(n.tok, "<token>"))
    bot, offset = Bot(cfg, n), 0
    print("pocket bot: listening to the configured chat only (Ctrl+C to stop)")
    while True:
        try:
            r = requests.get(f"https://api.telegram.org/bot{n.tok}/getUpdates",
                             params={"timeout": 25, "offset": offset}, timeout=35)
            body = r.json()
            if not body.get("ok"):
                print("getUpdates refused, HTTP", r.status_code)
                time.sleep(10)
                continue
            for u in body["result"]:
                offset = u["update_id"] + 1
                bot.on_update(u, n.chat)
        except Exception as e:  # keep listening through network errors
            print("poll failed, retrying:", str(e).replace(n.tok, "<token>"))
            time.sleep(5)
