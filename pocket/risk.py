from __future__ import annotations
import math
from .config import Cfg


class Risk:
    def __init__(self, cfg: Cfg):
        self.cfg = cfg
        self.trades = 0
        self.consec_losses = 0
        self.day_pnl = 0.0

    @property
    def risk_dollars(self) -> float:
        return self.cfg.equity * self.cfg.risk_pct / 100.0

    def allows(self, open_positions: int) -> tuple[bool, str]:
        c = self.cfg
        if self.trades >= c.max_trades_day:
            return False, "max trades per day"
        if open_positions >= c.max_positions:
            return False, "max open positions"
        if self.day_pnl <= -c.daily_loss_r * self.risk_dollars:
            return False, "daily loss limit"
        if self.consec_losses >= c.max_consec_losses:
            return False, "consecutive losses"
        return True, "ok"

    def size(self, premium: float) -> int:
        per = premium * 100 * self.cfg.premium_stop
        return int(math.floor(self.risk_dollars / per)) if per > 0 else 0

    def record(self, pnl: float):
        self.day_pnl += pnl
        self.consec_losses = self.consec_losses + 1 if pnl < 0 else 0
