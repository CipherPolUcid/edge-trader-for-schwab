from __future__ import annotations
from dataclasses import dataclass, field
import pandas as pd
from .config import Cfg
from .pocket import Card, PocketSide


@dataclass
class SymState:
    broke: bool = False
    broke_vol: float = 0.0
    last_bar: pd.Timestamp | None = None
    done: bool = False
    entry_errors: int = 0


@dataclass
class Signal:
    sym: str
    sgn: int
    ok: bool
    kind: str = ""                  # "break" | "retest"
    reason: str = ""
    rank: float = 0.0
    confirms: dict = field(default_factory=dict)
    price: float = 0.0
    rvol: float = 0.0
    time: pd.Timestamp | None = None


def regular(df: pd.DataFrame) -> pd.DataFrame:
    return df.between_time("09:30", "15:59")


def premarket(df: pd.DataFrame) -> pd.DataFrame:
    return df.between_time("04:00", "09:29")


def vwap(df: pd.DataFrame) -> float | None:
    r = regular(df)
    if r.empty or r["volume"].sum() <= 0:
        return None
    tp = (r["high"] + r["low"] + r["close"]) / 3
    return float((tp * r["volume"]).sum() / r["volume"].sum())


def pct_from_open(df: pd.DataFrame) -> float | None:
    r = regular(df)
    return None if r.empty else float(r["close"].iloc[-1] / r["open"].iloc[0] - 1)


def evaluate(card: Card, side: PocketSide, df: pd.DataFrame, spy: pd.DataFrame | None,
             st: SymState, cfg: Cfg, flow: float | None = None) -> Signal:
    sgn, sym = side.sgn, card.sym
    bar = df.iloc[-1]
    t = df.index[-1]
    sig = Signal(sym, sgn, False, time=t, price=float(bar["close"]))
    buf = max(cfg.buffer_atr * card.atr, 0.02)
    lvl = side.l1 + sgn * buf
    pocket = abs(side.l2 - side.l1)
    progress = sgn * (bar["close"] - side.l1) / pocket if pocket else 0.0
    rng = bar["high"] - bar["low"]
    cpos = 0.5 if rng <= 0 else ((bar["close"] - bar["low"]) / rng if sgn > 0 else (bar["high"] - bar["close"]) / rng)
    base = max(card.adv / 390.0 * cfg.open_vol_factor, 1.0)
    rvol = float(bar["volume"]) / base
    sig.rvol = rvol

    v = vwap(df)
    pm = premarket(df)
    ema9 = df["close"].ewm(span=9, adjust=False).mean().iloc[-1]
    ema20 = df["close"].ewm(span=20, adjust=False).mean().iloc[-1]
    rs = None
    spy_ok = None
    if spy is not None and len(spy):
        sp, so = pct_from_open(spy), pct_from_open(df)
        sv = vwap(spy)
        if sp is not None and so is not None:
            rs = sgn * (so - sp) > 0
        if sv is not None:
            spy_ok = sgn * (float(spy["close"].iloc[-1]) - sv) >= 0
    conf = {
        "vwap": None if v is None else sgn * (bar["close"] - v) > 0,
        "premkt_extreme": None if pm.empty else (bar["close"] > pm["high"].max() if sgn > 0 else bar["close"] < pm["low"].min()),
        "ema9_20": bool(sgn * (ema9 - ema20) > 0),
        "rel_strength": rs,
        "spy_vwap": spy_ok,
        "flow": None if flow is None else (flow >= 1.5 if sgn > 0 else flow <= 1 / 1.5),
    }
    sig.confirms = {k: bool(x) if x is not None else None for k, x in conf.items()}
    avail = [x for x in conf.values() if x is not None]
    n_ok = sum(1 for x in avail if x)
    need = min(cfg.min_confirms, len(avail))
    confirmed = len(avail) >= max(3, need) and n_ok >= need
    sig.rank = side.score + 5 * n_ok + 2 * min(rvol, 4)

    broke_bar = sgn * (bar["close"] - lvl) > 0
    if st.broke and sgn * (bar["close"] - (side.l1 - sgn * buf)) < 0:
        st.broke = False                              # closed back through L1: setup failed
    if broke_bar and progress > cfg.max_chase_frac:
        sig.reason = f"chased: {progress:.0%} of pocket already covered"
        st.broke = True
        return sig
    if broke_bar and rvol >= cfg.min_rvol and cpos >= cfg.close_pos:
        if confirmed:
            sig.ok, sig.kind, sig.reason = True, "break", f"break {side.l1:.2f}, rvol {rvol:.1f}, confirms {n_ok}/{len(avail)}"
            return sig
        st.broke, st.broke_vol = True, float(bar["volume"])
        sig.reason = f"break but confirms {n_ok}/{len(avail)} < {need}"
        return sig
    if cfg.allow_retest and st.broke:
        touched = sgn * ((bar["low"] if sgn > 0 else bar["high"]) - side.l1) <= buf
        reclaim = sgn * (bar["close"] - (side.l1 + sgn * buf * 0.5)) > 0 and sgn * (bar["close"] - bar["open"]) > 0
        lighter = bar["volume"] < st.broke_vol if st.broke_vol else True
        vw = v is not None and sgn * (bar["close"] - v) > 0
        if touched and reclaim and lighter and vw and confirmed and progress <= cfg.max_chase_frac:
            sig.ok, sig.kind, sig.reason = True, "retest", f"retest of {side.l1:.2f} held, confirms {n_ok}/{len(avail)}"
            return sig
    sig.reason = "no trigger"
    return sig
