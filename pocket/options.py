from __future__ import annotations
import math
from collections import Counter
from dataclasses import dataclass
from .config import Cfg


@dataclass
class OptQuote:
    symbol: str
    strike: float
    right: str            # "C" | "P"
    bid: float
    ask: float
    delta: float | None   # None when Schwab sent none: unknown, never 0
    volume: int = 0
    oi: int = 0

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def spread(self) -> float:
        return self.ask - self.bid


def occ_symbol(root: str, yymmdd: str, right: str, strike: float) -> str:
    return f"{root:<6}{yymmdd}{right}{int(round(strike * 1000)):08d}"


def parse_occ(sym: str):
    return sym[:6].strip(), sym[6:12], sym[12], int(sym[13:21]) / 1000.0


def _cdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(spot: float, k: float, t_years: float, iv: float, right: str):
    """Zero-rate Black-Scholes -> (price, delta). Used only by the replay provider."""
    if t_years <= 1e-9:
        intrinsic = max(spot - k, 0) if right == "C" else max(k - spot, 0)
        d = (1.0 if spot > k else 0.0) if right == "C" else (-1.0 if spot < k else 0.0)
        return intrinsic, d
    sd = iv * math.sqrt(t_years)
    d1 = (math.log(spot / k) + 0.5 * sd * sd) / sd
    d2 = d1 - sd
    if right == "C":
        return spot * _cdf(d1) - k * _cdf(d2), _cdf(d1)
    return k * _cdf(-d2) - spot * _cdf(-d1), _cdf(d1) - 1


def select(chain: list[OptQuote], sgn: int, cfg: Cfg) -> tuple[OptQuote | None, str]:
    right = "C" if sgn > 0 else "P"
    pool = [o for o in chain if o.right == right]
    if not pool:
        return None, "no contracts on this side of the chain"
    why = Counter()
    ok = []
    for o in pool:
        if o.bid <= 0 or o.ask <= 0:
            why["no bid or ask"] += 1
            continue
        if o.delta is None or o.delta != o.delta:          # missing or NaN: unknown, never 0
            why["missing delta"] += 1
            continue
        if not (cfg.delta_lo <= abs(o.delta) <= cfg.delta_hi):
            why["delta out of range"] += 1
            continue
        if o.mid < cfg.min_premium:
            why["premium below min"] += 1
            continue
        pct = o.spread / max(o.mid, 0.01) * 100
        if pct > cfg.max_spread_pct and o.spread > cfg.spread_floor_abs:
            why["spread too wide"] += 1
            continue
        if o.oi < cfg.min_oi and o.volume < cfg.min_opt_volume:
            why["no liquidity"] += 1
            continue
        ok.append(o)
    if not ok:
        return None, f"0 of {len(pool)} contracts pass: " + ", ".join(f"{n} {k}" for k, n in why.items())
    best = min(ok, key=lambda o: abs(abs(o.delta) - cfg.delta_target))
    return best, "ok"


def entry_limit(o: OptQuote, cfg: Cfg) -> float:
    return round(min(o.ask, o.mid + max(cfg.limit_offset, 0.25 * o.spread)), 2)
