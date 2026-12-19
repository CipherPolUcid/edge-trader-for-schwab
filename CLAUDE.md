# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

Requires Python 3.11+ (CI uses 3.11; a bare `python3` may be older, so use `python3.11`). There is no build step: the UI is plain JS/CSS/HTML served from `companion/static/` and each package's `static/`.

```bash
python3.11 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt   # Windows: setup.bat
cp .env.example .env                       # your Schwab app key and secret; never commit .env
.venv/bin/python -m companion.login        # Schwab OAuth; tokens go to ~/.schwabdev/tokens.db (Windows: login.bat)
.venv/bin/python -m companion              # dashboard at http://127.0.0.1:8770 (Windows: launch.bat)
.venv/bin/python -m companion --demo       # invented data, no Schwab calls, every order refused
.venv/bin/python -m companion --private    # hides carried positions and account value, for screen recordings

python -m pytest -q                                  # full suite (CI runs: python -m pytest tests -v)
python -m pytest tests/test_trading.py -q            # one file
python -m pytest tests/test_trading.py::test_name -q # one test
python -m pytest -k "bracket and stop" -q            # by keyword
```

No linter or formatter is configured (no ruff, flake8, or pyproject/setup.cfg). `scripts/capture_screenshots.py` retakes the README screenshots from `--demo`.

## Architecture

One local process. `companion/__main__.py` calls `app.main()`, which starts a FastAPI server (`companion/app.py`) bound to 127.0.0.1. It serves one page (`companion/static/index.html`, with `cockpit.js` and `cockpit.css`) and a JSON API, and runs a background poller thread and SQLite in the same process.

**Read path.** `poller.py` (`Poller`) is the only code that reads Schwab on a schedule. It runs one thread, and every request goes through one limiter (`MAX_PER_MIN`); a 429 pauses all companion requests. It rebuilds the cached state (`view.build_state`), where P&L comes from FIFO matching of fills in `pnl.py` and orders come from `orders.py`. GET handlers serve that cache and must not call Schwab. Each endpoint keeps its own last-success time, and the header's LIVE/STALE/DISCONNECTED light is derived from those times.

**Schwab boundary.** `schwab.py` builds two `schwabdev` clients, each wrapped in `ReadOnlyClient` with a method allowlist: `_ALLOWED` for reads and `_TRADING` for preview, place, cancel, replace, and option chains. A new Schwab call must be added to an allowlist on purpose. schwabdev's automatic retries are disabled, and the streamer is never opened. `make_client` refuses when the refresh token has under 2 hours left, so the background process never reaches a browser login prompt.

**Order path.** Every order goes through `trading.py` (`Trader`), the largest module. `/api/ticket/*` and `/api/position/*` are the entry points, and `bracket.py` does sizing and builds the bracket (`plan`, `bracket_order`, tick rounding). Rules enforced in code:
- Arming is off at startup and per session.
- Intent is written to `data/companion.db` before anything is sent, and a ticket id can be sent once.
- One submission at a time. A timeout or 5xx means UNKNOWN: it is never retried, and it blocks that symbol until Schwab confirms the order or the user presses Resolve.
- The click re-quotes. If price moved less than `LOCK_R` (0.1R) against the displayed plan, the click sends exactly what was shown. If it moved further, nothing is sent and the ticket shows the new numbers.

The only automatic order sends are two opt-in, per-trade features: Auto B/E (`trader.auto_breakeven`, called by the poller) and spread "Send when hit" (`spreads/spread_stop.py`).

**Local store.** `store.py` (`Store`) is SQLite at `data/companion.db`. It holds versioned transaction and order rows, quotes, one row per API request, tickets, settings, an actions log, and auto-B/E state. Demo mode uses `data/demo.db`.

**Optional packages.** `charts/`, `watch/`, `journal/`, `pad/`, and `spreads/` each expose `register(app, ...)`, which returns their feature names. `app.py` calls them around line 614, each import guarded, so a missing package does not stop the app. Each has its own `routes.py` and `static/`. Connections between them:
- `watch` observes the poller through `poller.watch`. It is read-only and gets no client or trader.
- `charts` uses the poller's low-priority `price_history` slot.
- `trading.py` imports `spreads` optionally.
- `watch/relay.py` reads live quotes from Edge Scanner on 127.0.0.1 (ports 7787, then 7777).

**Demo mode.** `--demo` swaps `Poller` for `DemoPoller` and points `trader.quote`, `expirations` and `chain` at `companion/demo.py`. `app.py`'s middleware refuses POSTs to `/api/ticket/*` and `/api/position/*`, and the spreads routes refuse on their own (`DEMO_REFUSAL`). A new order endpoint must be refused in demo mode the same way.

**Request guards.** The middleware in `app.py` rejects any Host header other than 127.0.0.1 or localhost, which blocks DNS rebinding. Every POST passes `_guard`, which requires the `X-Companion: 1` header and a same-origin Origin.

## Rules the code is built on

These come from `CONTRIBUTING.md`, which is the review standard. Read it before changing the order path.

1. Every order is the user's click. The only exceptions are the two opt-in features above. Order requests are never retried.
2. Protection is never removed first. Schwab cancels a symbol's working orders when a new order for it is entered, so a stop is changed by sending a new bracket, never by cancelling the stop and then sending another.
3. Unknown is never shown as zero or as complete. P&L carries its coverage (matched, estimated, unresolved, stale), and a stale connection disables the order buttons.
4. When unsure, refuse. An order with an unclear outcome blocks that symbol.
5. REST only. Never open Schwab's streamer, which allows one per user and may be held by another app.
6. Localhost only. A new network call, open port, background job, or file access outside the app folder needs an issue first.
7. Account data never enters the repo. `.env`, `data/`, the token file, and real screenshots stay out of commits, tests, fixtures, and issues. Tests use invented data.

## Tests

- Order logic (`trading.py`, `bracket.py`) is tested against the fake `Broker` in `tests/test_trading.py`. It simulates working orders, fills, replaces, and Schwab's cancel-on-new-order behavior. Cover the unhappy paths: no answer, 5xx, partial fills, and a position that changed in between.
- P&L tests use fills with hand-worked expected values.
- `tests/conftest.py` pins the spread desk's clock to 2026-11-03. The spread fixtures use contracts that expire in November 2026, and the desk refuses actions on expired contracts. Keep this when you add spread fixtures.
- A bug fix needs a test that fails without the fix.

## Pocket (`pocket/`, paper only, not yet committed)

A 0DTE options engine that sits beside `companion/` and reuses it. Its design is in `POCKET_STRATEGY.md`, and its
thresholds are untuned defaults.

- **Paper only.** `Cfg.mode` must be `"paper"`; `engine.py` raises otherwise. The engine decides its own entries and exits, so it stays paper until a live path is written deliberately. Trades are simulated and journaled. Nothing goes to Schwab.
- **Schwab connection.** `pocket/providers.py` (`SchwabProvider`) calls `companion.schwab.make_client` with `_ALLOWED` plus `option_chains` and `option_expiration_chain`. Order methods must stay out of that set.
- **Commands** (repo root, after `pip install -r requirements-pocket.txt`): `python -m pocket scan` (night-before watchlist), `live` (1-minute bars 09:31–10:15 ET), `replay` (with `--csv-dir`), `selftest` (synthetic day, no network). Config: `pocket/config.py`, overridable with `--config`; see `config.example.json`.
- **Tests:** `python -m pytest pocket/tests -q` (5 tests). A root `python -m pytest -q` also collects `pocket/tests`, which needs pandas from `requirements-pocket.txt`. CI runs only `tests/`.
- **Unverified:** the Schwab provider and the live loop have never run against Schwab. The `schwabdev` 4.0.0 call signatures and the candle and chain field names were written from memory. Check `_candles_to_df` and `SchwabProvider.chain` in `providers.py` first. Replay prices options with Black-Scholes, so its P&L checks logic only, not edge.
