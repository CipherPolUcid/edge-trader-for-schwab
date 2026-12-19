from datetime import date
import json
import pandas as pd
import pytest
from pocket.broker import PaperBroker, Position
from pocket.config import Cfg
from pocket.engine import Engine
from pocket.providers import FrameProvider, SchwabProvider, _candles_to_df, synthetic_frames
from pocket.pocket import detect
from pocket.run import run_live, run_replay, ts
from pocket.options import OptQuote, select
from pocket.risk import Risk
from pocket.journal import Journal, Notifier
from pocket.scanner import save_watchlist, scan


class Quiet(Notifier):
    def send(self, text):
        pass


def _cfg(tmp_path):
    c = Cfg()
    c.universe, c.data_dir = ["XYZ"], str(tmp_path)
    return c


def test_detects_long_pocket():
    c = Cfg()
    fr = synthetic_frames(date(2026, 12, 21))
    card = detect("XYZ", fr["XYZ"]["daily"], c, fr["SPY"]["daily"])
    assert card.long and 99.8 < card.long.l1 < 100.3 and card.long.l2 > 105
    assert card.short is None


def test_replay_enters_long_and_trails(tmp_path):
    c = _cfg(tmp_path)
    day = date(2026, 12, 21)
    out = run_replay(FrameProvider(synthetic_frames(day), c), c, day, Quiet())
    assert out["trades"] == 1
    t = out["detail"][0]
    assert t["side"] == "LONG" and t["stage"] == 2 and t["pnl"] > 0


def test_no_trade_when_confirms_fail(tmp_path):
    c = _cfg(tmp_path)
    c.min_rvol = 50.0
    day = date(2026, 12, 21)
    assert run_replay(FrameProvider(synthetic_frames(day), c), c, day, Quiet())["trades"] == 0


def test_option_filter_rejects_wide_spread():
    c = Cfg()
    wide = [OptQuote("X", 100, "C", 0.50, 1.00, 0.45, 500, 500)]
    assert select(wide, 1, c)[0] is None


def test_wide_percent_spread_inside_the_dollar_floor_passes():
    c = Cfg()
    q = [OptQuote("X", 100, "C", 0.20, 0.22, 0.45, 500, 500)]     # 2c wide on a 21c mid: 9.5%, under the $0.03 floor
    assert select(q, 1, c)[0] is not None


def test_spread_wider_than_the_floor_is_rejected():
    c = Cfg()
    q = [OptQuote("X", 100, "C", 0.20, 0.26, 0.45, 500, 500)]     # 6c wide on a 23c mid: 26%
    assert select(q, 1, c)[0] is None


def test_premium_below_minimum_is_rejected():
    c = Cfg()
    cheap = [OptQuote("X", 100, "C", 0.09, 0.11, 0.45, 500, 500)]  # mid 0.10
    q, why = select(cheap, 1, c)
    assert q is None and why == "0 of 1 contracts pass: 1 premium below min"


def test_all_missing_deltas_are_named_in_the_reason():
    chain = [OptQuote(f"X{i}", 100, "C", 0.9, 1.0, float("nan"), 500, 500) for i in range(3)]
    q, why = select(chain, 1, Cfg())
    assert q is None and why == "0 of 3 contracts pass: 3 missing delta"


def test_risk_sizing_and_limits():
    r = Risk(Cfg())
    assert r.size(1.00) == int(r.risk_dollars // 40)
    r.trades = 2
    assert not r.allows(0)[0]


OCC = "XYZ   261221C00100000"


class Resp:
    """Invented Schwab-shaped response: a status code and a JSON body."""

    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class FakeSchwab:
    """Replies per endpoint. A list reply for price_history is consumed one item per call."""

    def __init__(self, **replies):
        self.replies, self.price_calls = replies, 0

    def price_history(self, sym, **kw):
        self.price_calls += 1
        r = self.replies["price_history"]
        return r.pop(0) if isinstance(r, list) else r

    def option_chains(self, sym, **kw):
        return self.replies["option_chains"]

    def quotes(self, syms):
        return self.replies["quotes"]


def _provider(**replies):
    p = SchwabProvider.__new__(SchwabProvider)     # skip __init__: no login, no client
    p.c, p._cache, p._fetched, p._stale = FakeSchwab(**replies), {}, {}, {}
    return p


def _candles(day, *hms):
    return Resp(200, {"candles": [{"datetime": int(ts(day, hm).timestamp() * 1000), "open": 1.0, "high": 1.1,
                                   "low": 0.9, "close": 1.0, "volume": 100} for hm in hms]})


def test_missing_bid_is_unknown_not_zero():
    # a zero bid would read as a premium disaster stop and paper-sell at $0.01
    p = _provider(quotes=Resp(200, {OCC: {"quote": {"askPrice": 1.0}}}))
    assert p.option_quote(OCC, ts(date(2026, 12, 21), "10:00"), 100.0) is None


def test_schwab_error_raises_instead_of_reading_as_empty_data():
    p = _provider(price_history=Resp(429, {"message": "too many requests"}))
    with pytest.raises(RuntimeError):
        p.daily_bars("XYZ", 120, date(2026, 12, 21))


def test_chain_reads_contract_fields():
    js = {"callExpDateMap": {"2026-12-21:0": {"100.0": [{"symbol": OCC, "strikePrice": 100.0, "bid": 0.9,
                                                         "ask": 1.0, "delta": 0.5, "totalVolume": 300,
                                                         "openInterest": 800}]}},
          "putExpDateMap": {}}
    (q,) = _provider(option_chains=Resp(200, js)).chain("XYZ", ts(date(2026, 12, 21), "10:00"), 100.0)
    assert (q.symbol, q.right, q.bid, q.ask, q.delta, q.volume, q.oi) == (OCC, "C", 0.9, 1.0, 0.5, 300, 800)


def test_missing_delta_is_none_not_zero():
    js = {"callExpDateMap": {"2026-12-21:0": {"100.0": [{"symbol": OCC, "strikePrice": 100.0, "bid": 0.9,
                                                         "ask": 1.0, "totalVolume": 300, "openInterest": 800}]}},
          "putExpDateMap": {}}
    (q,) = _provider(option_chains=Resp(200, js)).chain("XYZ", ts(date(2026, 12, 21), "10:00"), 100.0)
    assert q.delta is None


def test_daily_candle_lands_on_its_session_date():
    ms = int(pd.Timestamp("2026-12-17 05:00", tz="UTC").timestamp() * 1000)   # midnight ET on 12-17
    df = _candles_to_df({"candles": [{"datetime": ms, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 10}]},
                        intraday=False)
    assert df.index[0] == pd.Timestamp("2026-12-17")


def test_intraday_refetches_until_the_bar_that_just_closed_is_in():
    day = date(2026, 12, 21)
    now = ts(day, "09:35") + pd.Timedelta(seconds=10)      # the 09:34 bar has just closed
    p = _provider(price_history=[_candles(day, "09:33"), _candles(day, "09:33", "09:34")])
    p.intraday("XYZ", now)                                 # stale: last bar is 09:33, not cached
    fresh = p.intraday("XYZ", now)                         # re-fetched
    assert fresh.index[-1] == ts(day, "09:34")
    p.intraday("XYZ", now)                                 # fresh view is cached now
    assert p.c.price_calls == 2


def test_intraday_makes_at_most_four_calls_a_minute():
    day = date(2026, 12, 21)
    now = ts(day, "09:35") + pd.Timedelta(seconds=10)
    p = _provider(price_history=[_candles(day, "09:33")] * 10)     # bar never arrives
    for _ in range(10):
        p.intraday("XYZ", now)
    assert p.c.price_calls == 4                            # one call and three refetches


def test_provider_allowlist_has_no_expiration_chain_or_orders(monkeypatch):
    from companion import schwab as sw
    seen = {}

    def fake_make_client(allowed):
        seen["allowed"] = allowed
        return object()

    monkeypatch.setattr(sw, "make_client", fake_make_client)
    SchwabProvider(Cfg())
    assert "option_expiration_chain" not in seen["allowed"]
    assert not seen["allowed"] & {"place_order", "replace_order", "cancel_order", "preview_order"}


def test_finish_keeps_unpriced_position_open(tmp_path):
    c = Cfg()
    c.universe, c.data_dir = ["XYZ"], str(tmp_path)
    day = date(2026, 12, 21)
    prov = FrameProvider(synthetic_frames(day), c)
    prov.option_quote = lambda *a: None                   # quote feed down at the close
    eng = Engine(c, prov, PaperBroker(c), Journal(c.data_dir, day, "t"), Quiet())
    eng.broker.open(Position("XYZ", 1, OCC, 2, 1.0, 100.0, ts(day, "09:35"), 100.0, 107.0, 1.5, 0.5, "break"))
    out = eng.finish(ts(day, "11:00"))
    assert out["trades"] == 0 and out["open"] == 1


class FakeClock:
    """Injected clock: sleep() moves time forward, so the live loop runs without waiting."""

    def __init__(self, start):
        self.t = start

    def now(self):
        return self.t

    def sleep(self, s):
        self.t += pd.Timedelta(seconds=s)
        if self.t > ts(self.t.date(), "17:00"):
            raise AssertionError("live loop ran past its deadline")


def test_live_stops_at_16_00_with_an_unpriced_position(tmp_path):
    c = _cfg(tmp_path)
    day = date(2026, 12, 21)
    prov = FrameProvider(synthetic_frames(day), c)
    save_watchlist(scan(prov, c, day), c, day)
    prov.option_quote = lambda *a: None                    # quotes never come back
    clock = FakeClock(ts(day, "09:25"))
    out = run_live(c, day, poll_s=60, provider=prov, notifier=Quiet(), clock=clock.now, sleep=clock.sleep)
    assert out["open"] == 1 and out["trades"] == 0
    lines = (tmp_path / "journal" / f"{day}_paper_live.jsonl").read_text().splitlines()
    events = [json.loads(x)["event"] for x in lines]
    assert "deadline" in events and "unpriced" in events


def test_live_day_is_today_in_et_and_nothing_else():
    from pocket.run import live_day
    today = date(2026, 12, 19)
    assert live_day(None, today) == today
    assert live_day("2026-12-19", today) == today
    with pytest.raises(ValueError):
        live_day("2026-12-21", today)


class FlakyChain(FrameProvider):
    """chain() raises for its first `fails` calls, like a dropped connection."""

    def __init__(self, frames, cfg, fails):
        super().__init__(frames, cfg)
        self.fails, self.calls = fails, 0

    def chain(self, sym, now, spot):
        self.calls += 1
        if self.calls <= self.fails:
            raise ConnectionError("transient")
        return super().chain(sym, now, spot)


def _ticks_before(eng, day, hm):
    t = ts(day, "09:31")
    while t < ts(day, hm):
        eng.tick(t)
        t += pd.Timedelta(minutes=1)


def test_transient_entry_error_retries_the_same_bar(tmp_path):
    c = _cfg(tmp_path)
    day = date(2026, 12, 21)
    prov = FlakyChain(synthetic_frames(day), c, fails=1)
    j = Journal(c.data_dir, day, "t")
    eng = Engine(c, prov, PaperBroker(c), j, Quiet())
    eng.arm(scan(prov, c, day), ts(day, "09:25"))
    _ticks_before(eng, day, "09:35")
    eng.tick(ts(day, "09:35"))                             # chain() raises: entry_error, bar not marked seen
    eng.tick(ts(day, "09:35"))                             # next poll, same bar: entered
    kinds = [e["event"] for e in j.events]
    assert kinds.count("entry_error") == 1 and kinds.count("entry") == 1


def test_entry_gives_up_after_three_errors(tmp_path):
    c = _cfg(tmp_path)
    day = date(2026, 12, 21)
    prov = FlakyChain(synthetic_frames(day), c, fails=99)
    j = Journal(c.data_dir, day, "t")
    eng = Engine(c, prov, PaperBroker(c), j, Quiet())
    eng.arm(scan(prov, c, day), ts(day, "09:25"))
    _ticks_before(eng, day, "09:35")
    for _ in range(5):
        eng.tick(ts(day, "09:35"))
    kinds = [e["event"] for e in j.events]
    assert prov.calls == 3 and kinds.count("entry_gave_up") == 1 and "entry" not in kinds


def test_notifier_reads_the_edge_telegram_names(monkeypatch):
    monkeypatch.setenv("EDGE_TELEGRAM_TOKEN", "111:invented")
    monkeypatch.setenv("EDGE_TELEGRAM_CHAT", "999")
    n = Notifier()
    assert (n.tok, n.chat) == ("111:invented", "999")


def test_failed_send_does_not_print_the_bot_token(monkeypatch, capsys):
    import requests
    monkeypatch.setenv("EDGE_TELEGRAM_TOKEN", "111:invented")
    monkeypatch.setenv("EDGE_TELEGRAM_CHAT", "999")

    def boom(url, **kw):
        raise requests.ConnectionError(f"Max retries exceeded with url: {url}")
    monkeypatch.setattr(requests, "post", boom)
    Notifier().send("test")
    assert "111:invented" not in capsys.readouterr().out
