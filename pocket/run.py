from __future__ import annotations
import argparse, json, time
from datetime import date, datetime, timedelta
import pandas as pd
from .broker import PaperBroker
from .config import Cfg
from .engine import Engine
from .journal import Journal, Notifier
from .providers import ET, CsvProvider, FrameProvider, SchwabProvider, synthetic_frames
from .scanner import card_text, load_watchlist, save_watchlist, scan


def next_trading_day(d: date | None = None) -> date:
    d = (d or date.today()) + timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


def ts(day: date, hm: str) -> pd.Timestamp:
    h, m = map(int, hm.split(":"))
    return pd.Timestamp(datetime(day.year, day.month, day.day, h, m), tz=ET)


def run_replay(provider, cfg: Cfg, day: date, notifier: Notifier | None = None, tag: str = "replay") -> dict:
    notifier = notifier or Notifier()
    cards = scan(provider, cfg, day)
    for c in cards:
        notifier.send(card_text(c))
    j = Journal(cfg.data_dir, day, tag)
    eng = Engine(cfg, provider, PaperBroker(cfg), j, notifier)
    eng.arm(cards, ts(day, "09:25"))
    t, end = ts(day, "09:31"), ts(day, "11:05")
    while t <= end:
        eng.tick(t)
        t += pd.Timedelta(minutes=1)
    return eng.finish(end)


LIVE_DEADLINE = "16:00"     # hard stop, open positions or not; finish() then reports anything it could not price


def live_day(arg: str | None, today: date) -> date:
    """`live` trades today only, in New York time: no --date means today, any other date is refused."""
    if arg is None:
        return today
    day = date.fromisoformat(arg)
    if day != today:
        raise ValueError(f"live trades today only ({today} ET), not {arg}")
    return day


def run_live(cfg: Cfg, day: date, poll_s: int = 5, *, provider=None, notifier=None, clock=None, sleep=time.sleep,
             stop=None):
    clock = clock or (lambda: pd.Timestamp.now(tz=ET))
    prov = SchwabProvider(cfg) if provider is None else provider
    n = Notifier() if notifier is None else notifier
    cards = load_watchlist(cfg, day)
    j = Journal(cfg.data_dir, day, "paper_live")
    eng = Engine(cfg, prov, PaperBroker(cfg), j, n)
    armed = False
    while True:
        if stop is not None and stop.is_set():      # /stop from the Telegram bot
            break
        now = clock()
        hm = now.strftime("%H:%M")
        if hm >= LIVE_DEADLINE:
            j.log("deadline", at=hm, open=len(eng.broker.positions))
            n.send(f"DEADLINE {LIVE_DEADLINE} ET: stopping with {len(eng.broker.positions)} position(s) open")
            break
        if hm >= "09:25" and not armed:
            eng.arm(cards, now)
            armed = True
        if armed and hm >= "09:31":
            try:
                eng.tick(now)
            except Exception as e:   # one failed poll must not end a paper session with a position open
                j.log("error", error=str(e))
                print("poll failed, retrying in", poll_s, "s:", e)
        if hm > cfg.flat_all and not eng.broker.positions:
            break
        sleep(poll_s)
    out = eng.finish(clock())
    n.send(f"Session done: {out['trades']} trades, paper P&L ${out['pnl']}, {out['open']} unpriced open")
    return out


def main():
    ap = argparse.ArgumentParser(prog="pocket", description="Pocket Strategy 0DTE (paper)")
    ap.add_argument("cmd", choices=["scan", "live", "replay", "selftest", "bot"])
    ap.add_argument("--date", help="trading day YYYY-MM-DD (scan/live: the day being traded)")
    ap.add_argument("--config")
    ap.add_argument("--csv-dir")
    a = ap.parse_args()
    cfg = Cfg.load(a.config)
    day = date.fromisoformat(a.date) if a.date else next_trading_day()
    if a.cmd == "selftest":
        day = date(2026, 12, 21)
        # a fresh folder per run: the journal opens in append mode, so a fixed path would pile up runs
        cfg.universe, cfg.data_dir = ["XYZ"], f"pocket_data_selftest/{datetime.now():%Y%m%d-%H%M%S}"
        out = run_replay(FrameProvider(synthetic_frames(day), cfg), cfg, day, tag="selftest")
        print("journal:", f"{cfg.data_dir}/journal/{day}_selftest.jsonl")
        print(json.dumps(out, indent=2, default=str))
    elif a.cmd == "scan":
        prov = SchwabProvider(cfg)
        cards = scan(prov, cfg, day)
        f = save_watchlist(cards, cfg, day)
        n = Notifier()
        n.send(f"POCKET WATCHLIST for {day}\n\n" + "\n\n".join(card_text(c) for c in cards) if cards else "No pockets passed filters")
        print("saved", f)
    elif a.cmd == "live":
        try:
            day = live_day(a.date, pd.Timestamp.now(tz=ET).date())
        except ValueError as e:
            ap.error(str(e))
        run_live(cfg, day)
    elif a.cmd == "bot":
        from .bot import run_bot
        run_bot(cfg)
    elif a.cmd == "replay":
        prov = CsvProvider(a.csv_dir, cfg.universe + [cfg.benchmark], cfg)
        print(json.dumps(run_replay(prov, cfg, day), indent=2, default=str))


if __name__ == "__main__":
    main()
