from __future__ import annotations
import pandas as pd
from .broker import Position
from .config import Cfg
from .signals import vwap


def atr_1m(df: pd.DataFrame, n: int = 14) -> float:
    x = df.tail(n + 1)
    pc = x["close"].shift(1)
    tr = pd.concat([x["high"] - x["low"], (x["high"] - pc).abs(), (x["low"] - pc).abs()], axis=1).max(axis=1)
    return float(tr.dropna().mean()) if len(tr.dropna()) else 0.0


def stop_level(pos: Position, df: pd.DataFrame, cfg: Cfg) -> float:
    """Underlying level whose breach on a 1-minute close exits the trade."""
    buf = max(cfg.buffer_atr * pos.atr, 0.02)
    struct = pos.l1 - pos.sgn * buf
    if pos.stage < 2:
        return struct
    last = df.iloc[-1]
    in_zone = abs(float(last["close"]) - pos.l2) <= cfg.l2_zone_atr * pos.atr
    extended = pos.sgn * (float(last["close"]) - (pos.l2 + pos.sgn * buf)) > 0
    k = cfg.l2_tighten_k if (in_zone and not extended) else cfg.trail_k
    dist = max(k * atr_1m(df), 0.1 * pos.atr)
    trail = pos.extreme - pos.sgn * dist
    return max(trail, pos.entry_spot) if pos.sgn > 0 else min(trail, pos.entry_spot)


def step(pos: Position, df: pd.DataFrame, bid: float, hm: str, cfg: Cfg, rvol: float) -> str | None:
    sgn = pos.sgn
    pos.peak_prem = max(pos.peak_prem, bid)
    if bid <= pos.entry_prem * (1 - cfg.premium_stop):
        return "premium disaster stop"
    since = df[df.index >= pos.entry_time]
    if hm >= cfg.flat_all:
        return "time: flat_all"
    if since.empty:
        return None
    pos.extreme = float(since["high"].max()) if sgn > 0 else float(since["low"].min())
    pos.extreme = max(pos.extreme, pos.entry_spot) if sgn > 0 else min(pos.extreme, pos.entry_spot)
    bar = df.iloc[-1]
    close = float(bar["close"])
    pocket = abs(pos.l2 - pos.l1)
    moved = sgn * (pos.extreme - pos.entry_spot)
    if pos.stage < 2 and (moved >= cfg.be_at_r * pos.r_dist or moved >= cfg.be_pocket_frac * pocket):
        pos.stage = 2
    lvl = stop_level(pos, df, cfg)
    if sgn * (close - lvl) < 0:
        return "structural stop" if pos.stage < 2 else "trailing stop"
    if pos.stage >= 2:
        v = vwap(df)
        if v is not None and sgn * (close - v) < 0:
            return "lost VWAP"
        rng = float(bar["high"] - bar["low"])
        near_l2 = abs(close - pos.l2) <= cfg.l2_zone_atr * pos.atr or sgn * (float(bar["high"] if sgn > 0 else bar["low"]) - pos.l2) >= 0
        if near_l2 and rng > 0:
            wick = (bar["high"] - max(bar["open"], bar["close"])) if sgn > 0 else (min(bar["open"], bar["close"]) - bar["low"])
            cpos = (bar["close"] - bar["low"]) / rng if sgn > 0 else (bar["high"] - bar["close"]) / rng
            if (wick / rng >= 0.6 and sgn * (bar["close"] - bar["open"]) < 0) or (rvol >= 3 and cpos < 0.4):
                return "L2 rejection"
    if pos.peak_prem >= pos.entry_prem * (1 + cfg.giveback_arm):
        floor = pos.peak_prem - cfg.giveback_pct * (pos.peak_prem - pos.entry_prem)
        if bid <= floor:
            return "premium giveback trail"
    if hm >= cfg.flat_unstaged and pos.stage < 2:
        return "time: unstaged flat"
    return None
