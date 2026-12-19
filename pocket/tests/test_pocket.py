from datetime import date
import pandas as pd
import pytest
from pocket.broker import PaperBroker, Position
from pocket.config import Cfg
from pocket.engine import Engine
from pocket.providers import FrameProvider, SchwabProvider, _candles_to_df, synthetic_frames
from pocket.pocket import detect
from pocket.run import run_replay, ts
from pocket.options import OptQuote, select
from pocket.risk import Risk
from pocket.journal import Journal, Notifier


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


def test_cheap_contract_passes_on_the_dollar_floor():
    c = Cfg()
    cheap = [OptQuote("X", 100, "C", 0.04, 0.06, 0.45, 500, 500)]     # 2c wide on a 5c mid: 40%, under the $0.03 floor
    assert select(cheap, 1, c)[0] is not None


def test_cheap_contract_wider_than_the_floor_is_rejected():
    c = Cfg()
    cheap = [OptQuote("X", 100, "C", 0.02, 0.10, 0.45, 500, 500)]     # 8c wide on a 6c mid
    assert select(cheap, 1, c)[0] is None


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
    def __init__(self, **replies):
        self.replies = replies

    def price_history(self, sym, **kw):
        return self.replies["price_history"]

    def option_chains(self, sym, **kw):
        return self.replies["option_chains"]

    def quotes(self, syms):
        return self.replies["quotes"]


def _provider(**replies):
    p = SchwabProvider.__new__(SchwabProvider)     # skip __init__: no login, no client
    p.c, p._cache = FakeSchwab(**replies), {}
    return p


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


def test_daily_candle_lands_on_its_session_date():
    ms = int(pd.Timestamp("2026-12-17 05:00", tz="UTC").timestamp() * 1000)   # midnight ET on 12-17
    df = _candles_to_df({"candles": [{"datetime": ms, "open": 1, "high": 2, "low": 0.5, "close": 1.5, "volume": 10}]},
                        intraday=False)
    assert df.index[0] == pd.Timestamp("2026-12-17")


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
