from __future__ import annotations
import random
from dataclasses import dataclass, field
from .config import Cfg
from .options import OptQuote


@dataclass
class Position:
    sym: str
    sgn: int
    contract: str
    qty: int
    entry_prem: float
    entry_spot: float
    entry_time: object
    l1: float
    l2: float
    atr: float
    r_dist: float
    kind: str
    stage: int = 1
    peak_prem: float = 0.0
    extreme: float = 0.0           # highest high (long) / lowest low (short) since entry
    be_armed: bool = False
    fees: float = 0.0


class PaperBroker:
    """Simulated fills only. There is no live order path in this package."""

    def __init__(self, cfg: Cfg):
        self.cfg = cfg
        self.rng = random.Random(cfg.seed)
        self.positions: list[Position] = []
        self.closed: list[dict] = []

    def buy(self, q: OptQuote, qty: int, limit: float) -> float | None:
        if limit >= q.ask:
            px = q.ask + self.cfg.slip
        elif self.rng.random() < self.cfg.fill_prob_passive:
            px = limit
        else:
            return None
        return round(px, 2)

    def sell(self, q: OptQuote) -> float:
        return round(max(q.bid - self.cfg.slip, 0.01), 2)

    def open(self, pos: Position):
        pos.fees = self.cfg.commission * pos.qty
        pos.peak_prem = pos.entry_prem
        pos.extreme = pos.entry_spot
        self.positions.append(pos)

    def close(self, pos: Position, px: float, when, reason: str) -> dict:
        fees = pos.fees + self.cfg.commission * pos.qty
        pnl = (px - pos.entry_prem) * 100 * pos.qty - fees
        rec = dict(sym=pos.sym, side="LONG" if pos.sgn > 0 else "SHORT", contract=pos.contract, qty=pos.qty,
                   entry=pos.entry_prem, exit=px, pnl=round(pnl, 2), ret_pct=round((px / pos.entry_prem - 1) * 100, 1),
                   entry_time=str(pos.entry_time), exit_time=str(when), reason=reason, kind=pos.kind,
                   peak_prem=pos.peak_prem, stage=pos.stage)
        self.positions.remove(pos)
        self.closed.append(rec)
        return rec
