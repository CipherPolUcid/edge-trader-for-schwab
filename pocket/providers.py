from __future__ import annotations
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
from .config import Cfg
from .options import OptQuote, bs, occ_symbol, parse_occ

ET = ZoneInfo("America/New_York")
COLS = ["open", "high", "low", "close", "volume"]


def _candles_to_df(js: dict, intraday: bool) -> pd.DataFrame:
    c = js.get("candles") or []
    if not c:
        return pd.DataFrame(columns=COLS)
    df = pd.DataFrame(c)
    idx = pd.to_datetime(df["datetime"], unit="ms", utc=True).dt.tz_convert(ET)
    df = df[COLS].astype(float)
    df.index = idx if intraday else idx.dt.normalize().dt.tz_localize(None)
    return df.sort_index()


def _f(x, default=0.0) -> float:
    try:
        v = float(x)
        return default if v != v else v
    except (TypeError, ValueError):
        return default


def _delta(x) -> float | None:
    v = _f(x, float("nan"))
    return None if v != v else v        # missing or NaN stays unknown, never 0


def _json(r) -> dict:
    # a 429 or 401 must not read as an empty market: the caller sees the error, not a quiet tape
    if r.status_code != 200:
        raise RuntimeError(f"Schwab returned HTTP {r.status_code}")
    return r.json()


class SchwabProvider:
    """REST polling through companion.schwab (schwabdev). Read-only allowlist: no order methods."""

    def __init__(self, cfg: Cfg):
        from companion import schwab as sw
        allowed = frozenset(sw._ALLOWED | {"option_chains"})
        self.c = sw.make_client(allowed)
        self.cfg = cfg
        self._cache: dict = {}
        self._fetched: dict = {}     # (sym, minute) -> price-history calls made this minute
        self._stale: dict = {}       # (sym, minute) -> last view that was missing the bar that just closed

    def daily_bars(self, sym: str, n: int, day) -> pd.DataFrame:
        r = self.c.price_history(sym, periodType="year", period=1, frequencyType="daily", frequency=1)
        df = _candles_to_df(_json(r), intraday=False)
        return df[df.index < pd.Timestamp(day)].tail(n)

    def intraday(self, sym: str, now: pd.Timestamp) -> pd.DataFrame:
        key = (sym, now.strftime("%Y%m%d%H%M"))
        if key in self._cache:
            return self._cache[key]
        calls = self._fetched.get(key, 0)
        if calls > 3:               # hard cap: one call and three refetches per symbol per minute
            return self._stale[key]
        r = self.c.price_history(sym, periodType="day", period=1, frequencyType="minute", frequency=1,
                                 needExtendedHoursData=True)
        self._fetched[key] = calls + 1
        df = _candles_to_df(_json(r), intraday=True)
        df = df[df.index.date == now.date()]
        df = df[df.index + pd.Timedelta(minutes=1) <= now]
        if len(df) and df.index[-1] == now.floor("min") - pd.Timedelta(minutes=1):
            self._cache = {k: v for k, v in self._cache.items() if k[1] == key[1]}
            self._cache[key] = df
        else:
            self._stale[key] = df   # the bar that just closed is not in yet: the next poll fetches again
        return df

    def chain(self, sym: str, now: pd.Timestamp, spot: float) -> list[OptQuote]:
        d = now.date()
        r = self.c.option_chains(sym, contractType="ALL", strikeCount=14, includeUnderlyingQuote=False,
                                 fromDate=d, toDate=d)
        js = _json(r)
        out = []
        for key, right in (("callExpDateMap", "C"), ("putExpDateMap", "P")):
            for _exp, strikes in (js.get(key) or {}).items():
                for _k, lst in strikes.items():
                    for o in lst:
                        out.append(OptQuote(o["symbol"], _f(o.get("strikePrice")), right, _f(o.get("bid")), _f(o.get("ask")),
                                            _delta(o.get("delta")), int(_f(o.get("totalVolume"))), int(_f(o.get("openInterest")))))
        return out

    def option_quote(self, contract: str, now, spot: float) -> OptQuote | None:
        js = _json(self.c.quotes([contract]))
        q = (js.get(contract) or {}).get("quote")
        if not q or q.get("bidPrice") is None:
            return None     # unknown, not zero: a zero bid would trip the premium stop
        _, _, right, k = parse_occ(contract)
        return OptQuote(contract, k, right, _f(q.get("bidPrice")), _f(q.get("askPrice")), _delta(q.get("delta")))

    def flow(self, sym: str, now) -> float | None:
        return None      # hook: call/put ask-side volume ratio from your own chain polling

    def has_event(self, sym: str, day) -> bool:
        return False     # earnings/news: use cfg.exclude, or plug a calendar here

    def options_liquid(self, sym: str) -> bool:
        return True


class FrameProvider:
    """Replay provider over in-memory frames: {sym: {"daily": df, "m1": df}}. Options priced by Black-Scholes."""

    def __init__(self, frames: dict, cfg: Cfg):
        self.f, self.cfg = frames, cfg

    def daily_bars(self, sym, n, day):
        d = self.f[sym]["daily"]
        return d[d.index < pd.Timestamp(day)].tail(n)

    def intraday(self, sym, now):
        m = self.f[sym]["m1"]
        m = m[m.index.date == now.date()]
        return m[m.index + pd.Timedelta(minutes=1) <= now]

    def _t(self, now) -> float:
        close = now.replace(hour=16, minute=0, second=0, microsecond=0)
        mins = max((close - now).total_seconds() / 60.0, 0.0)
        return mins / (390.0 * 252.0)

    def chain(self, sym, now, spot):
        step = 0.5 if spot < 50 else 1.0 if spot < 200 else 2.5 if spot < 500 else 5.0
        base = round(spot / step) * step
        yymmdd = now.strftime("%y%m%d")
        out = []
        for i in range(-12, 13):
            k = base + i * step
            for right in ("C", "P"):
                out.append(self._q(sym, yymmdd, right, k, spot, now))
        return out

    def _q(self, sym, yymmdd, right, k, spot, now):
        px, dl = bs(spot, k, self._t(now), self.cfg.synthetic_iv, right)
        half = max(0.01, 0.015 * px)
        return OptQuote(occ_symbol(sym, yymmdd, right, k), k, right, max(round(px - half, 2), 0.01),
                        round(px + half, 2) if px > 0.02 else 0.03, dl, 500, 1000)

    def option_quote(self, contract, now, spot):
        root, yymmdd, right, k = parse_occ(contract)
        return self._q(root, yymmdd, right, k, spot, now)

    def flow(self, sym, now):
        return None

    def has_event(self, sym, day):
        return False

    def options_liquid(self, sym):
        return True


class CsvProvider(FrameProvider):
    """Folder with SYM_daily.csv (date,open,high,low,close,volume) and SYM_1m.csv (datetime[ET or UTC offset],open,...)."""

    def __init__(self, folder: str, syms: list[str], cfg: Cfg):
        frames = {}
        for s in syms:
            p1, p2 = Path(folder) / f"{s}_daily.csv", Path(folder) / f"{s}_1m.csv"
            if not (p1.exists() and p2.exists()):
                continue
            d = pd.read_csv(p1, index_col=0, parse_dates=True)
            m = pd.read_csv(p2, index_col=0, parse_dates=True)
            m.index = pd.to_datetime(m.index, utc=True).tz_convert(ET) if m.index.tz else m.index.tz_localize(ET)
            frames[s] = {"daily": d[COLS], "m1": m[COLS]}
        super().__init__(frames, cfg)


def synthetic_frames(day: date, seed: int = 11) -> dict:
    """One engineered ticker (XYZ) with a clean long pocket 100 -> 108, plus a flat SPY that drifts up."""
    rng = np.random.default_rng(seed)
    days = pd.bdate_range(end=pd.Timestamp(day) - pd.Timedelta(days=1), periods=130)
    n = len(days)
    close = np.empty(n)
    close[:35] = np.linspace(100, 107, 35)
    close[35:60] = np.linspace(107, 97, 25)
    for i in range(60, n):
        close[i] = 98.2 + 1.2 * np.sin(i / 3.0) + rng.normal(0, 0.15)
    close[-1] = 99.4
    hi = close + np.abs(rng.normal(0.6, 0.15, n))
    lo = close - np.abs(rng.normal(0.6, 0.15, n))
    for i in range(62, n - 1, 6):
        hi[i] = 100.0 + rng.normal(0, 0.03)
    hi[28] = 108.0
    lo[-1] = min(lo[-1], 98.0)
    hi[-1] = 99.8
    vol = np.where(np.arange(n) < 60, 400_000, 1_400_000).astype(float) * rng.uniform(0.9, 1.1, n)
    op = np.r_[close[0], close[:-1]]
    daily = pd.DataFrame(dict(open=op, high=np.maximum(hi, np.maximum(op, close)), low=np.minimum(lo, np.minimum(op, close)),
                              close=close, volume=vol), index=days)

    def intr(path_fn, base_vol):
        idx = pd.date_range(pd.Timestamp(day).replace(hour=4), pd.Timestamp(day).replace(hour=15, minute=59), freq="1min", tz=ET)
        idx = idx[(idx.time < pd.Timestamp("09:00").time()) | (idx.time >= pd.Timestamp("09:30").time())]
        px = np.array([path_fn(t) for t in idx])
        o = np.r_[px[0], px[:-1]]
        noise = np.abs(rng.normal(0, 0.04, len(px)))
        v = np.array([base_vol(t) for t in idx]) * rng.uniform(0.8, 1.2, len(px))
        return pd.DataFrame(dict(open=o, high=np.maximum(o, px) + noise, low=np.minimum(o, px) - noise, close=px, volume=v), index=idx)

    def xyz(t):
        m = (t.hour * 60 + t.minute) - 570
        if m < 0:
            return 99.5
        if m < 4:
            return 99.5 + 0.1 * m
        if m < 7:
            return 99.9 + 0.2 * (m - 3)
        if m < 40:
            return 100.7 + 0.2 * (m - 7)
        if m < 50:
            return 107.3 + 0.03 * (m - 40)
        return 107.6 - 0.18 * (m - 50)

    def xvol(t):
        m = (t.hour * 60 + t.minute) - 570
        if m < 0:
            return 1_000
        return 22_000 if 4 <= m < 8 else 12_000 if m < 45 else 8_000
    spy_daily = daily.copy() * 0 + np.linspace(450, 460, n)[:, None]
    spy_daily["volume"] = 60_000_000.0
    spy_daily["high"] += 1.5
    spy_daily["low"] -= 1.5

    def spy(t):
        m = (t.hour * 60 + t.minute) - 570
        return 459.5 + 0.004 * max(m, -60)
    return {"XYZ": {"daily": daily, "m1": intr(xyz, xvol)},
            "SPY": {"daily": spy_daily, "m1": intr(spy, lambda t: 80_000)}}
