from __future__ import annotations
import json
from dataclasses import dataclass, field, asdict, fields
from pathlib import Path


@dataclass
class Cfg:
    mode: str = "paper"                       # only "paper" is implemented
    universe: list = field(default_factory=lambda: ["SPY", "QQQ", "IWM", "AAPL", "NVDA", "TSLA", "AMZN", "META", "MSFT", "PLTR"])
    exclude: list = field(default_factory=list)   # earnings / event names for tomorrow
    benchmark: str = "SPY"
    data_dir: str = "pocket_data"

    # night-before scan
    lookback_daily: int = 120
    swing_w: int = 3
    zone_tol_atr: float = 0.15
    near_l1_atr: float = 0.6
    min_l1_strength: float = 1.5
    min_l2_strength: float = 1.0
    min_pocket_atr: float = 1.0
    fallback_pocket_atr: float = 2.0          # used when no resistance exists beyond L1
    max_hvn_frac: float = 0.30                # max share of high-volume-node bins inside the pocket
    min_score: float = 55.0
    top_n: int = 5

    # pre-market
    max_gap_progress: float = 0.5             # drop if pre-market already covered this share of the pocket

    # live trigger
    buffer_atr: float = 0.03
    min_rvol: float = 1.5
    open_vol_factor: float = 3.0              # opening-minute volume vs an average minute (tune per ticker)
    close_pos: float = 0.65
    min_confirms: int = 4
    max_chase_frac: float = 0.45
    allow_retest: bool = True
    entry_start: str = "09:31"
    entry_cutoff: str = "10:15"

    # option selection
    delta_lo: float = 0.35
    delta_hi: float = 0.55
    delta_target: float = 0.45
    min_premium: float = 0.15                 # mid below this is too cheap to fill and size sensibly
    max_spread_pct: float = 5.0
    spread_floor_abs: float = 0.03            # pennies-wide cheap contracts pass even when the % is wide
    min_oi: int = 100
    min_opt_volume: int = 50
    limit_offset: float = 0.02
    synthetic_iv: float = 0.35                # replay only

    # risk
    equity: float = 25000.0
    risk_pct: float = 0.75
    premium_stop: float = 0.40                # disaster stop on the option premium
    max_trades_day: int = 2
    max_positions: int = 1
    daily_loss_r: float = 2.0
    max_consec_losses: int = 2

    # exits (no fixed take-profit)
    be_at_r: float = 1.0
    be_pocket_frac: float = 0.40
    trail_k: float = 3.0                      # chandelier multiple on 1-minute ATR
    l2_zone_atr: float = 0.15
    l2_tighten_k: float = 1.5
    giveback_arm: float = 0.50                # premium gain that arms the giveback trail
    giveback_pct: float = 0.275               # share of peak open profit that may be given back
    flat_unstaged: str = "10:30"
    flat_all: str = "11:00"

    # paper fills
    slip: float = 0.01
    fill_prob_passive: float = 0.6
    commission: float = 0.65
    seed: int = 7

    @classmethod
    def load(cls, path: str | None):
        c = cls()
        if path and Path(path).exists():
            d = json.loads(Path(path).read_text())
            names = {f.name for f in fields(cls)}
            for k, v in d.items():
                if k in names:
                    setattr(c, k, v)
        return c

    def dump(self, path):
        Path(path).write_text(json.dumps(asdict(self), indent=2))
