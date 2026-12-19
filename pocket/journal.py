from __future__ import annotations
import json, os
from datetime import datetime
from pathlib import Path


class Journal:
    def __init__(self, data_dir: str, day, tag: str = "paper"):
        self.dir = Path(data_dir) / "journal"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / f"{day}_{tag}.jsonl"
        self.events: list[dict] = []

    def log(self, event: str, /, **kw):
        rec = {"event": event, **kw}
        self.events.append(rec)
        with open(self.path, "a") as f:
            f.write(json.dumps(rec, default=str) + "\n")


class Notifier:
    """Telegram alerts if EDGE_TELEGRAM_TOKEN and EDGE_TELEGRAM_CHAT are set (the names companion/watch uses); otherwise prints."""

    def __init__(self):
        self.tok = os.environ.get("EDGE_TELEGRAM_TOKEN")
        self.chat = os.environ.get("EDGE_TELEGRAM_CHAT")

    def send(self, text: str):
        print(text)
        if not (self.tok and self.chat):
            return
        try:
            import requests
            requests.post(f"https://api.telegram.org/bot{self.tok}/sendMessage",
                          json={"chat_id": self.chat, "text": text[:4000]}, timeout=5)
        except Exception as e:  # alerts must never break the engine; the token never goes to the console
            print("telegram failed:", str(e).replace(self.tok, "<token>"))
