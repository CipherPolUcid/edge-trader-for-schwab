# Pocket Strategy 0DTE: Architecture and Runbook (paper-first, Schwab core)

Built on `CipherPolUcid/edge-trader-for-schwab`. The package `pocket/` sits next to `companion/` and reuses `companion.schwab.make_client`, which wraps `schwabdev` with a method allowlist and no automatic retries. The pocket engine extends that allowlist with `option_chains` only. It never exposes `place_order`, so it cannot send a live order.

**Status:** paper only. `Cfg.mode` must be `"paper"` and the engine refuses to start otherwise. Live trading would need a deliberate adapter on top of `companion/trading.py`.

## 1. Strategy in one paragraph

The method follows how Mr Investr describes his approach in public videos. He finds a daily-chart pocket: a clean gap between a key level (L1) and the next significant level (L2). He trades the break of L1 at the open with plain 0DTE calls or puts, within the first ~45 minutes. His exact thresholds are not public, so every number here is a tunable default to backtest and paper-trade, not a claim about his edge.

## 2. Module map

| File | Job |
|---|---|
| `config.py` | Every threshold in one `Cfg` dataclass (JSON override). |
| `levels.py` | ATR, swing pivots, zone clustering, daily volume profile (HVN/LVN). |
| `pocket.py` | Finds and scores long and short pockets per ticker. |
| `scanner.py` | Night-before scan, watchlist JSON, Telegram-ready cards. |
| `signals.py` | Per-bar trigger, retest, confirmations, one state object per ticker. |
| `options.py` | 0DTE contract selection and limit price. Black-Scholes is used for replay only. |
| `risk.py` | Sizing, trade cap, daily loss limit, consecutive-loss stop. |
| `broker.py` | Paper broker: ask/bid fills, slippage, passive-fill probability, commissions. |
| `manager.py` | Stage machine and exits (no fixed take-profit). |
| `engine.py` | Arms names, ticks each minute, arbitrates direction, enters and exits. |
| `providers.py` | `SchwabProvider` (REST polling), `CsvProvider` and synthetic frames for replay. |
| `journal.py` | JSONL journal of every evaluation, skip, entry and exit, plus Telegram notifier. |
| `run.py` | CLI: `scan`, `live`, `replay`, `selftest`. |

## 3. Daily flow

### 3.1 Night before (`python -m pocket scan`)

1. Filter the universe: drop `cfg.exclude` names (earnings or events), names with fewer than 60 daily bars, and illiquid-option names.
2. Build level zones from swing highs and lows, prior-day high and low, EMA20, SMA50 and round numbers. Cluster levels within 0.15 ATR.
3. For each direction find L1: the nearest zone with strength >= 1.5 that sits within 0.6 ATR ahead of the close, or just behind it (-0.25 ATR).
4. Find L2: the next zone beyond L1 with strength >= 1.0. If none exists, use a measured move of 2 ATR and discount the score by 20%.
5. Reject if the pocket is narrower than 1.0 ATR, or if more than 30% of its volume-profile bins are high-volume nodes.
6. Score 0-100:
   - width 30 points
   - L1 strength 20
   - relative strength vs SPY 15
   - trend alignment 15
   - proximity to L1 10
   - volume compression 10
7. Keep the top 5 names with a score of at least 55. Save `pocket_data/watchlists/<date>.json` and send one card per ticker.

Example card (from the self-test):

```
XYZ  score 72 | close 99.40 | ATR 1.51
  LONG (CALLS): trigger L1 100.00 -> decision zone L2 107.57 | pocket 7.57 = 5.0 ATR | score 72
    watch: bar closes above 100.00 on volume, holds above VWAP and pre-market high, SPY aligned; invalidation back through 99.95
```

### 3.2 Pre-market (09:25 ET)

Re-check pre-market data for each armed name. Drop a side if pre-market price has already covered 50% or more of the pocket, because the move has already been paid for.

### 3.3 Live state machine (09:31-10:15 ET, one evaluation per completed 1-minute bar)

**Bullish trigger** (bearish is the exact mirror):
- the bar closes above L1 plus a buffer (0.03 ATR or at least $0.02)
- relative volume is at least 1.5
- the close sits in the top 35% of the bar's range
- the break has not yet covered 45% of the pocket (no chasing)

**Confirmations** (at least 4 of the available ones; unavailable items such as options flow are skipped):
- price above VWAP
- price above the pre-market high (below the pre-market low for shorts)
- EMA9 above EMA20 on 1-minute bars
- stock outperforming SPY since the open
- SPY above its own VWAP
- optional options-flow ratio (`SchwabProvider.flow` is a hook for you to fill)

**Retest entry:** after a break that failed the confirmations or arrived without enough volume, enter when price pulls back to L1, holds it, prints a reclaim candle on lighter volume than the break bar, stays above VWAP and passes the confirmations. If price closes back through L1 by the buffer, the setup resets.

**Direction arbiter:** if a name triggers both ways, skip it. Otherwise rank candidates by pocket score + 5 per confirmation + 2 per unit of relative volume (capped), and take the best one. The cap is 2 trades a day and 1 open position.

### 3.4 Option entry

- Same-day expiry only. Names without a 0DTE chain are skipped and logged.
- Calls for longs, puts for shorts, delta 0.35-0.55, target 0.45.
- Spread must be at most 5% of the mid or at most $0.03 (the absolute floor covers pennies-wide cheap contracts). Require open interest >= 100 or volume >= 50.
- Mid must be at least $0.15 (`Cfg.min_premium`). A missing delta is a rejection, never a zero; the journal's `skip` line gives the counts.
- Limit price is mid plus the larger of $0.02 and a quarter of the spread, capped at the ask.
- Contracts = risk dollars / (premium x 100 x premium-stop fraction). Default risk is 0.75% of equity, with a 40% premium stop.

### 3.5 Exits (no fixed take-profit)

Nothing sells at a preset gain. Exits are stops, trails or failure signals:

1. **Premium disaster stop** at -40%.
2. **Structural stop** (stage 1): a 1-minute close back through L1 by the buffer.
3. **Stage 2** starts once the underlying moves +1R, or 40% of the pocket, in your favor. The stop then becomes the tighter of a chandelier trail (extreme price - 3 x 1-minute ATR, floored at 0.1 daily ATR) and the entry price.
4. **L2 handling:** within 0.15 ATR of L2, the chandelier multiple tightens from 3.0 to 1.5, and a rejection candle (long wick, or a high-volume reversal bar) exits. If price closes beyond L2 plus the buffer, the normal multiple returns and the trade keeps trailing.
5. **VWAP loss** exits in stage 2.
6. **Premium giveback trail:** once the premium is up 50%, exit if it gives back 27.5% of its peak open profit. It scales with the win, not a cap.
7. **Time:** an unstaged trade is flattened at 10:30, and everything is flat by 11:00. Both are configurable.

Not implemented in v1: a 5-minute EMA9 exit, scale-outs, and holding past 11:00.

## 4. Risk and kill switches

- Daily loss limit of 2R, a halt after 2 consecutive losses, and a 2-trade cap.
- Every evaluation, skip, entry and exit is written to `pocket_data/journal/<date>_<tag>.jsonl` with reasons.
- Telegram alerts if `EDGE_TELEGRAM_TOKEN` and `EDGE_TELEGRAM_CHAT` are in `.env` (the same names `companion/watch` uses).

## 5. Setup

```bash
git clone https://github.com/CipherPolUcid/edge-trader-for-schwab.git
cd edge-trader-for-schwab
# copy the pocket/ folder and requirements-pocket.txt into the repo root
pip install -r requirements.txt -r requirements-pocket.txt
python -m companion.login           # existing Schwab login (7-day refresh token)
python -m pocket selftest           # synthetic day, no network
python -m pytest -q pocket/tests
python -m pocket scan               # run after the close; saves tomorrow's watchlist
python -m pocket live               # run before 09:25 ET on the trading day (paper)
```

Notes on Schwab behavior:
- The repo avoids the streamer on purpose (Schwab allows one per user), so `SchwabProvider` polls REST. Live mode polls every 5 seconds. Load is about 6 price-history calls a minute plus one quote per open position every 5 seconds, so keep the watchlist small.
- Candle and chain field names follow `schwabdev` 4.0.0. If your version differs, adjust `_candles_to_df` and `SchwabProvider.chain` in `providers.py`.
- Schwab only lists same-day expiries for some names. SPY, QQQ and IWM are the safest.

## 6. Replay and promotion to live

- `python -m pocket replay --date YYYY-MM-DD --csv-dir DIR` reads `SYM_daily.csv` and `SYM_1m.csv` for each name plus SPY, and runs the same engine code. Replay prices options with Black-Scholes at `synthetic_iv` (0.35 by default), so treat replay P&L as a logic check, not evidence of edge.
- Real evidence comes from paper-trading against live Schwab quotes. Fills use the ask plus slippage, or the limit with a 60% fill chance.
- Suggested bar before any live adapter: 100 or more paper trades, positive expectancy after costs, drawdown inside your limit, and stable results across SPY regimes. Compare the trailing exits against a few fixed-target alternatives on the same trades.

## 7. Known limits

- `open_vol_factor` (3.0) is a rough stand-in for opening-minute volume. Replace it with per-ticker intraday volume baselines from your own history.
- The earnings and event filter relies on `cfg.exclude`. Plug a calendar into `has_event`.
- The self-test path is engineered to break out and trend, so its +668% result is a logic check only.
