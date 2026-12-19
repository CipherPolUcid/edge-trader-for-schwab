import threading
import time
from datetime import date

import pandas as pd

from pocket import launch_argv
from pocket.bot import Bot
from pocket.config import Cfg
from pocket.journal import Notifier
from pocket.providers import FrameProvider, synthetic_frames
from pocket.run import run_live, ts
from pocket.scanner import save_watchlist, scan

DAY = date(2026, 12, 21)


class Rec(Notifier):
    """Records replies instead of sending them; no network."""

    def __init__(self):
        super().__init__()
        self.sent = []

    def send(self, text):
        self.sent.append(text)


def _cfg(tmp_path):
    c = Cfg()
    c.universe, c.data_dir = ["XYZ"], str(tmp_path)
    return c


def _msg(text, chat="999", age=0):
    return {"update_id": 1, "message": {"chat": {"id": int(chat)}, "text": text, "date": int(time.time()) - age}}


def _bot(tmp_path, now_hm="10:00", live_runner=None):
    c = _cfg(tmp_path)
    n = Rec()
    b = Bot(c, n, provider=FrameProvider(synthetic_frames(DAY), c), live_runner=live_runner or (lambda *a, **k: None),
            now=lambda: ts(DAY, now_hm))
    return b, n


def test_launch_only_with_telegram_set_up_and_not_in_demo(monkeypatch):
    monkeypatch.setenv("EDGE_TELEGRAM_TOKEN", "111:invented")
    monkeypatch.setenv("EDGE_TELEGRAM_CHAT", "999")
    assert launch_argv(demo=True) is None
    assert launch_argv(demo=False)[-2:] == ["pocket", "bot"]
    monkeypatch.delenv("EDGE_TELEGRAM_CHAT")
    assert launch_argv(demo=False) is None


def test_other_chats_get_no_answer(tmp_path):
    b, n = _bot(tmp_path)
    b.on_update(_msg("/status", chat="1"), "999")
    assert n.sent == []


def test_messages_older_than_two_minutes_are_ignored(tmp_path):
    b, n = _bot(tmp_path)
    b.on_update(_msg("/live confirm", age=600), "999")     # a command sent before a restart
    assert n.sent == [] and b.live is None


def test_status_reports_a_stopped_loop(tmp_path):
    b, n = _bot(tmp_path)
    b.on_update(_msg("/status"), "999")
    assert "live loop: stopped" in n.sent[-1]


def test_live_needs_confirm_then_a_watchlist_then_stop(tmp_path):
    started = []

    def fake_live(cfg, day, notifier=None, stop=None, provider=None, **kw):
        started.append(day)
        stop.wait(5)

    b, n = _bot(tmp_path, live_runner=fake_live)
    b.on_update(_msg("/live"), "999")
    assert "/live confirm" in n.sent[-1] and b.live is None
    b.on_update(_msg("/live confirm"), "999")
    assert "No watchlist" in n.sent[-1] and b.live is None
    b.on_update(_msg("/scan"), "999")
    assert "XYZ" in n.sent[-1]
    b.on_update(_msg("/live confirm"), "999")
    assert "started" in n.sent[-1]
    b.on_update(_msg("/stop"), "999")
    assert "Stopping" in n.sent[-1]
    b.live.join(5)
    assert started == [DAY] and not b.live.is_alive()


def test_live_does_not_start_after_1600(tmp_path):
    b, n = _bot(tmp_path, now_hm="16:01")
    b.on_update(_msg("/live confirm"), "999")
    assert "does not start" in n.sent[-1] and b.live is None


def test_stop_ends_the_live_loop_before_any_wait(tmp_path):
    c = _cfg(tmp_path)
    prov = FrameProvider(synthetic_frames(DAY), c)
    save_watchlist(scan(prov, c, DAY), c, DAY)
    stop = threading.Event()
    stop.set()
    sleeps = []
    # if stop were ignored, the clock reaches the deadline after three waits, so the test cannot hang
    clock = lambda: ts(DAY, "16:00" if len(sleeps) >= 3 else "09:40")
    out = run_live(c, DAY, poll_s=60, provider=prov, notifier=Rec(), clock=clock, sleep=sleeps.append, stop=stop)
    assert len(sleeps) == 0 and out["open"] == 0


def test_menu_lists_the_four_commands_for_your_chat_only(monkeypatch):
    import types
    from pocket import bot
    sent = {}

    def fake_post(url, json=None, timeout=None):
        sent.update(url=url, json=json)
        return types.SimpleNamespace(status_code=200, json=lambda: {"ok": True, "result": True})

    monkeypatch.setattr(bot.requests, "post", fake_post)
    assert bot.set_menu("111:invented", "999") is True
    assert sent["url"].endswith("/setMyCommands")
    assert [c["command"] for c in sent["json"]["commands"]] == ["status", "scan", "live", "stop"]
    assert sent["json"]["scope"] == {"type": "chat", "chat_id": "999"}


def test_menu_reports_when_telegram_refuses(monkeypatch):
    import types
    from pocket import bot
    monkeypatch.setattr(bot.requests, "post",
                        lambda *a, **k: types.SimpleNamespace(status_code=400, json=lambda: {"ok": False}))
    assert bot.set_menu("111:invented", "999") is False
