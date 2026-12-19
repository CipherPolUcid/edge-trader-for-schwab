from __future__ import annotations
import pandas as pd
from .broker import PaperBroker, Position
from .config import Cfg
from .journal import Journal, Notifier
from .manager import step
from .options import entry_limit, select
from .pocket import Card
from .risk import Risk
from .signals import SymState, evaluate, regular, premarket


class Engine:
    def __init__(self, cfg: Cfg, provider, broker: PaperBroker, journal: Journal, notifier: Notifier):
        if cfg.mode != "paper":
            raise RuntimeError("Only paper mode is implemented. Wire a live broker adapter deliberately, not by config.")
        self.cfg, self.p, self.broker, self.j, self.n = cfg, provider, broker, journal, notifier
        self.risk = Risk(cfg)
        self.cards: dict[str, Card] = {}
        self.state: dict[str, SymState] = {}

    def arm(self, cards: list[Card], now: pd.Timestamp):
        for c in cards:
            df = self.p.intraday(c.sym, now)
            pm = premarket(df) if df is not None and len(df) else None
            drop = None
            if pm is not None and not pm.empty:
                last = float(pm["close"].iloc[-1])
                for s in (c.long, c.short):
                    if s and s.sgn * (last - s.l1) / abs(s.l2 - s.l1) >= self.cfg.max_gap_progress:
                        setattr(c, "long" if s.sgn > 0 else "short", None)
                        self.j.log("premarket_drop", sym=c.sym, side=s.name, pm_last=last, reason="gap covered pocket")
            if c.long or c.short:
                self.cards[c.sym] = c
                self.state[c.sym] = SymState()
                self.j.log("armed", sym=c.sym, long=c.long, short=c.short)
        self.n.send("ARMED: " + ", ".join(self.cards) if self.cards else "No names armed")

    def _rvol(self, c: Card, df: pd.DataFrame) -> float:
        base = max(c.adv / 390.0 * self.cfg.open_vol_factor, 1.0)
        return float(df["volume"].iloc[-1]) / base

    def tick(self, now: pd.Timestamp):
        hm = now.strftime("%H:%M")
        for pos in list(self.broker.positions):
            df = self.p.intraday(pos.sym, now)
            if df is None or df.empty:
                continue
            q = self.p.option_quote(pos.contract, now, float(df["close"].iloc[-1]))
            if q is None:
                continue
            reason = step(pos, df, q.bid, hm, self.cfg, self._rvol(self.cards[pos.sym], df))
            if reason:
                rec = self.broker.close(pos, self.broker.sell(q), now, reason)
                self.risk.record(rec["pnl"])
                self.j.log("exit", **rec)
                self.n.send(f"EXIT {rec['sym']} {rec['side']} {rec['reason']} pnl ${rec['pnl']:.0f} ({rec['ret_pct']}%)")
        if not (self.cfg.entry_start <= hm <= self.cfg.entry_cutoff):
            return
        ok, why = self.risk.allows(len(self.broker.positions))
        if not ok:
            return
        spy = self.p.intraday(self.cfg.benchmark, now)
        cands = []
        for sym, c in self.cards.items():
            st = self.state[sym]
            if st.done:
                continue
            df = self.p.intraday(sym, now)
            if df is None or df.empty or regular(df).empty or df.index[-1] == st.last_bar:
                continue
            sigs = []
            for s in (c.long, c.short):
                if s:
                    sg = evaluate(c, s, df, spy, st, self.cfg, self.p.flow(sym, now))
                    if sg.reason != "no trigger":
                        self.j.log("eval", sym=sym, side=s.name, ok=sg.ok, reason=sg.reason, confirms=sg.confirms, rvol=round(sg.rvol, 2), t=sg.time)
                    sigs.append(sg)
            good = [x for x in sigs if x.ok]
            if len(good) > 1:
                self.j.log("skip", sym=sym, reason="both directions triggered")
            elif good:
                cands.append(good[0])
            st.last_bar = df.index[-1]      # seen only once evaluated: a failed entry retries this bar
        for sg in sorted(cands, key=lambda x: -x.rank):
            try:
                self._enter(sg, now)
            except Exception as e:
                st = self.state[sg.sym]
                st.last_bar = None          # the same bar is evaluated again on the next poll
                st.entry_errors += 1
                self.j.log("entry_error", sym=sg.sym, error=str(e), attempt=st.entry_errors)
                if st.entry_errors >= 3:
                    st.done = True
                    self.j.log("entry_gave_up", sym=sg.sym, attempts=st.entry_errors)
            if not self.risk.allows(len(self.broker.positions))[0]:
                break

    def _enter(self, sg, now):
        c = self.cards[sg.sym]
        side = c.side(sg.sgn)
        chain = self.p.chain(sg.sym, now, sg.price)
        q, why = select(chain, sg.sgn, self.cfg)
        if q is None:
            self.j.log("skip", sym=sg.sym, reason=why)
            return
        lim = entry_limit(q, self.cfg)
        qty = self.risk.size(lim)
        if qty < 1:
            self.j.log("skip", sym=sg.sym, reason=f"premium {lim} too large for risk budget")
            return
        px = self.broker.buy(q, qty, lim)
        if px is None:
            self.j.log("unfilled", sym=sg.sym, contract=q.symbol, limit=lim)
            return
        buf = max(self.cfg.buffer_atr * c.atr, 0.02)
        r = max(abs(sg.price - (side.l1 - side.sgn * buf)), 0.15 * c.atr)
        pos = Position(sg.sym, sg.sgn, q.symbol, qty, px, sg.price, now, side.l1, side.l2, c.atr, r, sg.kind)
        self.broker.open(pos)
        self.risk.trades += 1
        self.state[sg.sym].done = True
        self.j.log("entry", sym=sg.sym, side=side.name, contract=q.symbol, qty=qty, fill=px, spot=sg.price, kind=sg.kind, why=sg.reason, confirms=sg.confirms)
        self.n.send(f"ENTRY (paper) {sg.sym} {side.name} {q.symbol} x{qty} @ {px:.2f} | {sg.reason}")

    def finish(self, now: pd.Timestamp) -> dict:
        for pos in list(self.broker.positions):
            df = self.p.intraday(pos.sym, now)
            q = self.p.option_quote(pos.contract, now, float(df["close"].iloc[-1])) if len(df) else None
            if q is None:
                # unknown is not zero: leave it open and say so, rather than book an invented exit
                self.j.log("unpriced", contract=pos.contract, reason="no quote at session end")
                continue
            rec = self.broker.close(pos, self.broker.sell(q), now, "end of session")
            self.risk.record(rec["pnl"])
            self.j.log("exit", **rec)
        tot = sum(t["pnl"] for t in self.broker.closed)
        out = dict(trades=len(self.broker.closed), pnl=round(tot, 2), open=len(self.broker.positions), detail=self.broker.closed)
        self.j.log("summary", trades=out["trades"], pnl=out["pnl"], open=out["open"])
        return out
