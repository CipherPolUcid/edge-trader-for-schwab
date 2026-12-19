from __future__ import annotations
import json
from pathlib import Path
from .config import Cfg
from .pocket import Card, detect


def scan(provider, cfg: Cfg, day) -> list[Card]:
    bench = provider.daily_bars(cfg.benchmark, cfg.lookback_daily, day)
    out = []
    for sym in cfg.universe:
        if sym in cfg.exclude or provider.has_event(sym, day):
            continue
        d = provider.daily_bars(sym, cfg.lookback_daily, day)
        if d is None or len(d) < 60:
            continue
        if not provider.options_liquid(sym):
            continue
        c = detect(sym, d, cfg, bench)
        if c.best >= cfg.min_score:
            out.append(c)
    out.sort(key=lambda c: -c.best)
    return out[: cfg.top_n]


def card_text(c: Card) -> str:
    lines = [f"{c.sym}  score {c.best:.0f} | close {c.close:.2f} | ATR {c.atr:.2f}"]
    for s in (c.long, c.short):
        if not s:
            continue
        arrow = "CALLS" if s.sgn > 0 else "PUTS"
        lines.append(f"  {s.name} ({arrow}): trigger L1 {s.l1:.2f} -> decision zone L2 {s.l2:.2f} | pocket {abs(s.l2 - s.l1):.2f} = {s.width_atr:.1f} ATR"
                     f"{' (no L2, measured-move)' if s.no_l2 else ''} | score {s.score:.0f}")
        inv = s.l1 - s.sgn * 0.03 * c.atr
        lines.append(f"    watch: bar closes {'above' if s.sgn > 0 else 'below'} {s.l1:.2f} on volume, holds {'above' if s.sgn > 0 else 'below'} VWAP and pre-market "
                     f"{'high' if s.sgn > 0 else 'low'}, SPY aligned; invalidation back through {inv:.2f}")
    return "\n".join(lines)


def save_watchlist(cards: list[Card], cfg: Cfg, day) -> Path:
    p = Path(cfg.data_dir) / "watchlists"
    p.mkdir(parents=True, exist_ok=True)
    f = p / f"{day}.json"
    f.write_text(json.dumps([c.to_dict() for c in cards], indent=2, default=str))
    return f


def load_watchlist(cfg: Cfg, day) -> list[Card]:
    from .pocket import PocketSide
    raw = json.loads((Path(cfg.data_dir) / "watchlists" / f"{day}.json").read_text())
    cards = []
    for r in raw:
        lo = PocketSide(**r["long"]) if r.get("long") else None
        sh = PocketSide(**r["short"]) if r.get("short") else None
        cards.append(Card(r["sym"], r["close"], r["atr"], r["adv"], lo, sh))
    return cards
