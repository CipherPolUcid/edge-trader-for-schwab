from __future__ import annotations
import math
from dataclasses import dataclass, field
import numpy as np
import pandas as pd


def atr(d: pd.DataFrame, n: int = 14) -> float:
    pc = d["close"].shift(1)
    tr = pd.concat([d["high"] - d["low"], (d["high"] - pc).abs(), (d["low"] - pc).abs()], axis=1).max(axis=1)
    return float(tr.rolling(n, min_periods=3).mean().iloc[-1])


def swing_points(d: pd.DataFrame, w: int = 3):
    h, l = d["high"].values, d["low"].values
    hi, lo = [], []
    for i in range(w, len(d) - w):
        if h[i] == h[i - w:i + w + 1].max():
            hi.append(float(h[i]))
        if l[i] == l[i - w:i + w + 1].min():
            lo.append(float(l[i]))
    return hi, lo


def round_step(p: float) -> float:
    return 1 if p < 25 else 5 if p < 100 else 10 if p < 300 else 25 if p < 1000 else 50


@dataclass
class Zone:
    price: float
    strength: float
    kinds: set = field(default_factory=set)


def build_zones(d: pd.DataFrame, a: float, w: int = 3, tol_atr: float = 0.15) -> list[Zone]:
    close = float(d["close"].iloc[-1])
    raw: list[tuple[float, float, str]] = []
    hi, lo = swing_points(d, w)
    raw += [(p, 1.0, "swing") for p in hi + lo]
    raw += [(float(d["high"].iloc[-1]), 1.0, "pdh"), (float(d["low"].iloc[-1]), 1.0, "pdl")]
    ema20 = float(d["close"].ewm(span=20, adjust=False).mean().iloc[-1])
    raw.append((ema20, 0.5, "ema20"))
    if len(d) >= 50:
        raw.append((float(d["close"].rolling(50).mean().iloc[-1]), 0.5, "sma50"))
    st = round_step(close)
    k0, k1 = math.floor((close - 6 * a) / st), math.ceil((close + 6 * a) / st)
    raw += [(k * st, 0.5, "round") for k in range(k0, k1 + 1)]
    raw.sort()
    tol = tol_atr * a
    zones: list[Zone] = []
    cur: list = []
    for p, wt, kind in raw:
        if cur and p - cur[-1][0] > tol:
            zones.append(_mk(cur)); cur = []
        cur.append((p, wt, kind))
    if cur:
        zones.append(_mk(cur))
    return zones


def _mk(cur) -> Zone:
    ws = sum(c[1] for c in cur)
    return Zone(sum(c[0] * c[1] for c in cur) / ws, ws, {c[2] for c in cur})


def volume_profile(d: pd.DataFrame, bars: int = 60, nbins: int = 60):
    x = d.tail(bars)
    lo, hi = float(x["low"].min()), float(x["high"].max())
    edges = np.linspace(lo, hi, nbins + 1)
    vol = np.zeros(nbins)
    for _, r in x.iterrows():
        i0 = max(0, min(nbins - 1, int(np.searchsorted(edges, r["low"], side="right") - 1)))
        i1 = max(0, min(nbins - 1, int(np.searchsorted(edges, r["high"], side="right") - 1)))
        vol[i0:i1 + 1] += r["volume"] / (i1 - i0 + 1)
    centers = (edges[:-1] + edges[1:]) / 2
    hvn = vol > 1.25 * vol.mean()
    return centers, vol, hvn


def hvn_fraction(profile, a: float, b: float) -> float:
    centers, _, hvn = profile
    lo, hi = min(a, b), max(a, b)
    m = (centers > lo) & (centers < hi)
    return float(hvn[m].mean()) if m.any() else 0.0
