from datetime import date
import pandas as pd
from pocket.config import Cfg
from pocket.providers import FrameProvider, synthetic_frames
from pocket.pocket import detect
from pocket.run import run_replay
from pocket.options import OptQuote, select
from pocket.risk import Risk
from pocket.journal import Notifier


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


def test_risk_sizing_and_limits():
    r = Risk(Cfg())
    assert r.size(1.00) == int(r.risk_dollars // 40)
    r.trades = 2
    assert not r.allows(0)[0]
