from __future__ import annotations
from dataclasses import dataclass, field, asdict
from typing import Optional
import pandas as pd
from .config import Cfg
from .levels import atr, build_zones, volume_profile, hvn_fraction


@dataclass
class PocketSide:
    sgn: int                 # +1 long (calls), -1 short (puts)
    l1: float
    l2: float
    width_atr: float
    score: float
    l1_strength: float
    no_l2: bool = False
    notes: list = field(default_factory=list)

    @property
    def name(self) -> str:
        return "LONG" if self.sgn > 0 else "SHORT"


@dataclass
class Card:
    sym: str
    close: float
    atr: float
    adv: float
    long: Optional[PocketSide] = None
    short: Optional[PocketSide] = None

    @property
    def best(self) -> float:
        return max([s.score for s in (self.long, self.short) if s] or [0.0])

    def side(self, sgn: int) -> Optional[PocketSide]:
        return self.long if sgn > 0 else self.short

    def to_dict(self):
        return asdict(self)


def _ret(d: pd.DataFrame, n: int = 10) -> float:
    return float(d["close"].iloc[-1] / d["close"].iloc[-1 - n] - 1) if len(d) > n else 0.0


def detect(sym: str, d: pd.DataFrame, cfg: Cfg, bench: pd.DataFrame | None = None) -> Card:
    d = d.tail(cfg.lookback_daily)
    close = float(d["close"].iloc[-1])
    a = atr(d)
    zones = build_zones(d, a, cfg.swing_w, cfg.zone_tol_atr)
    prof = volume_profile(d)
    card = Card(sym, close, a, float(d["volume"].tail(20).mean()))
    rs_raw = _ret(d) - (_ret(bench) if bench is not None and len(bench) > 11 else 0.0)
    ema20 = float(d["close"].ewm(span=20, adjust=False).mean().iloc[-1])
    sma50 = float(d["close"].rolling(50).mean().iloc[-1]) if len(d) >= 50 else ema20
    comp = float(d["volume"].tail(5).mean() / max(d["volume"].tail(20).mean(), 1.0))
    for sgn in (1, -1):
        ahead = lambda p: sgn * (p - close)
        cands = [z for z in zones if -0.25 * a <= ahead(z.price) <= cfg.near_l1_atr * a and z.strength >= cfg.min_l1_strength]
        if not cands:
            continue
        l1 = min(cands, key=lambda z: ahead(z.price))
        beyond = sorted([z for z in zones if sgn * (z.price - l1.price) > cfg.zone_tol_atr * a * 1.5
                         and z.strength >= cfg.min_l2_strength], key=lambda z: sgn * z.price)
        no_l2 = not beyond
        l2p = l1.price + sgn * cfg.fallback_pocket_atr * a if no_l2 else beyond[0].price
        width = abs(l2p - l1.price) / a
        if width < cfg.min_pocket_atr:
            continue
        hv = hvn_fraction(prof, l1.price, l2p)
        if hv > cfg.max_hvn_frac:
            continue
        trend = 1.0 if sgn * (ema20 - sma50) > 0 and sgn * (close - sma50) > 0 else 0.5 if sgn * (close - ema20) > 0 else 0.0
        rs = max(0.0, min(1.0, 0.5 + sgn * rs_raw / 0.10))
        score = (30 * min(width / 2.5, 1) + 20 * min(l1.strength / 4, 1) + 15 * rs + 15 * trend
                 + 10 * max(0.0, 1 - ahead(l1.price) / (cfg.near_l1_atr * a + 1e-9) if ahead(l1.price) > 0 else 1.0)
                 + 10 * max(0.0, min(1.0, 1.4 - comp)))
        if no_l2:
            score *= 0.8
        side = PocketSide(sgn, round(l1.price, 2), round(l2p, 2), round(width, 2), round(score, 1),
                          l1.strength, no_l2,
                          [f"L1 kinds={sorted(l1.kinds)}", f"hvn_frac={hv:.2f}", f"rs10={rs_raw:+.3f}", f"trend={trend}"])
        if sgn > 0:
            card.long = side
        else:
            card.short = side
    return card
