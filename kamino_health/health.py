"""Loading market state from chain, pricing, per-loan health and the aggregate snapshot.

Health (Kamino's rule): a loan is liquidatable when
    borrow-factor-adjusted debt  >=  sum(collateral value x liquidation threshold)   ("unhealthy borrow value")
We report  health = adjusted debt / unhealthy borrow value  (1.0 = on the line) and  distance = 1 - health,
i.e. how far the loan's liquidation-weighted collateral could shrink (or adjusted debt grow) before liquidation.
For a loan with stablecoin debt this is exactly the collateral price drop that triggers liquidation.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from .layout import (HAS_DEBT_OFFSET, KLEND, O_BASE, O_LEN, OBLIGATION_SIZE, RESERVE_SIZE, Market, Obligation,
                     Reserve, scope_entry)
from .rpc import Rpc, b58encode

log = logging.getLogger("kamino_health")

# Asset families moved together in the stress test (classified by reserve symbol; see README "Approximations").
# LST = SOL liquid-staking tokens (move with SOL in a SOL scenario; can also "depeg" from SOL on their own).
FAMILIES = ("SOL", "LST", "BTC", "ETH", "STABLE", "OTHER")
STABLES = {"USDC", "USDT", "PYUSD", "USDS", "USDG", "FDUSD", "USDE", "SUSDE", "EURC", "UXD", "USDH", "CASH", "AUSD",
           "USD1", "USX", "EUSX", "USDY", "SYRUPUSDC"}
LST_EXTRA = {"INF"}   # LSTs whose symbol does not end in "SOL"


def family(symbol: str) -> str:
    n = symbol.upper()
    if n in STABLES or n.startswith("USD"):
        return "STABLE"
    if "BTC" in n:
        return "BTC"
    if n in ("ETH", "WETH") or n.endswith("ETH"):
        return "ETH"
    if n in ("SOL", "WSOL"):
        return "SOL"
    if n in LST_EXTRA or n.endswith("SOL"):
        return "LST"
    return "OTHER"


def correlated(coll_symbol: str, debt_symbol: str) -> bool:
    """True for 'same-asset' loans (LST->SOL loops, stable->stable, BTC->BTC): their distance barely moves with the
    USD price; it moves with the exchange rate / peg between the two assets instead."""
    g = lambda s: {"LST": "SOL"}.get(family(s), family(s))
    return g(coll_symbol) == g(debt_symbol) and g(coll_symbol) != "OTHER"


@dataclass
class Loan:
    addr: str
    health: float
    debt: float            # USD
    coll: float            # USD
    adj_debt: float        # borrow-factor adjusted debt, USD
    unhealthy: float       # liquidation-threshold weighted collateral, USD
    main_coll: str
    main_debt: str
    coll_assets: list
    debt_assets: list
    eg: int
    # per-family contributions (index = FAMILIES) used by the stress test
    f_unh: tuple
    f_adj: tuple
    f_debt: tuple

    @property
    def distance(self) -> float:
        return 1.0 - self.health


class MarketState:
    """Everything read from chain for one market at one moment."""

    def __init__(self, rpc: Rpc, market: str):
        self.rpc = rpc
        self.market_addr = market
        self.market: Market | None = None
        self.reserves: dict[str, Reserve] = {}
        self.obligations: dict[str, Obligation] = {}
        self.prices: dict[str, float] = {}       # reserve -> USD price used
        self.price_src: dict[str, str] = {}      # reserve -> "scope" | "reserve"
        self.price_age: dict[str, float] = {}    # reserve -> seconds since the oracle entry was written
        self.slot = 0
        self.fetched_at = 0.0

    # ------------------------------------------------------------------ loading
    def load(self, with_obligations: bool = True) -> None:
        t0 = time.time()
        acc = self.rpc.get_multiple([self.market_addr])
        if self.market_addr not in acc:
            raise RuntimeError(f"market account {self.market_addr} not found")
        self.market = Market(self.market_addr, acc[self.market_addr])
        self.load_reserves()
        self.load_prices()
        if with_obligations:
            self.load_obligations()
        self.slot = self.rpc.call("getSlot", [{"commitment": "confirmed"}])
        self.fetched_at = time.time()
        log.info("loaded %d reserves, %d obligations with debt in %.1fs (%d RPC calls)", len(self.reserves),
                 len(self.obligations), time.time() - t0, self.rpc.calls)

    def load_reserves(self) -> None:
        rows = self.rpc.get_program_accounts(KLEND, [{"dataSize": RESERVE_SIZE},
                                                     {"memcmp": {"offset": 32, "bytes": self.market_addr}}])
        self.reserves = {pk: Reserve(pk, d) for pk, d in rows}

    def load_obligations(self) -> None:
        # only loans with debt (has_debt flag = 1), and only the bytes the health math needs
        rows = self.rpc.get_program_accounts(
            KLEND,
            [{"dataSize": OBLIGATION_SIZE}, {"memcmp": {"offset": 32, "bytes": self.market_addr}},
             {"memcmp": {"offset": HAS_DEBT_OFFSET, "bytes": b58encode(b"\x01")}}],
            data_slice={"offset": O_BASE, "length": O_LEN})
        self.obligations = {pk: Obligation(pk, d) for pk, d in rows}

    def load_prices(self) -> None:
        """Price each reserve from the Scope oracle entries its config points at (product of the chain);
        fall back to the price stored on the reserve at its last refresh."""
        feeds = sorted({r.scope_feed for r in self.reserves.values() if r.scope_chain})
        scope = self.rpc.get_multiple(feeds) if feeds else {}
        now = time.time()
        for addr, r in self.reserves.items():
            p, ts_min = None, None
            d = scope.get(r.scope_feed)
            if d is not None and r.scope_chain:
                p = 1.0
                for i in r.scope_chain:
                    q, _slot, ts = scope_entry(d, i)
                    if not q:
                        p = None
                        break
                    p *= q
                    ts_min = ts if ts_min is None else min(ts_min, ts)
            if p:
                self.prices[addr], self.price_src[addr] = p, "scope"
                self.price_age[addr] = max(0.0, now - ts_min) if ts_min else None
            else:
                self.prices[addr], self.price_src[addr] = r.stored_price, "reserve"
                self.price_age[addr] = max(0.0, now - r.stored_price_ts) if r.stored_price_ts else None

    # ------------------------------------------------------------------ health
    def loan(self, o: Obligation, price_mode: str = "oracle") -> Loan | None:
        """price_mode "oracle" (current Scope prices) or "stored" (prices stored on reserves; for validation)."""
        eg = self.market.elevation_groups.get(o.eg) if o.eg else None
        nf = len(FAMILIES)
        f_unh, f_adj, f_debt = [0.0] * nf, [0.0] * nf, [0.0] * nf
        coll = unh = 0.0
        cvals, dvals = [], []
        for ra, amt in o.deps:
            r = self.reserves.get(ra)
            if r is None:
                continue
            px = self.prices[ra] if price_mode == "oracle" else r.stored_price
            v = amt * r.liq_per_ctoken / r.scale * px
            w = v * (eg[0] if eg else r.liq_threshold)    # elevation group overrides the reserve threshold
            coll += v
            unh += w
            f_unh[FAMILIES.index(family(r.symbol))] += w
            cvals.append((v, r.symbol))
        debt = adj = 0.0
        for ra, amt, cum in o.bors:
            r = self.reserves.get(ra)
            if r is None:
                continue
            px = self.prices[ra] if price_mode == "oracle" else r.stored_price
            # accrue interest since the loan's last refresh using the reserve's cumulative borrow rate
            v = amt * (r.cum_borrow_rate / cum if cum else 1.0) / r.scale * px
            a = v * (1.0 if eg else r.borrow_factor)      # borrow factor is 1 inside elevation groups
            debt += v
            adj += a
            fi = FAMILIES.index(family(r.symbol))
            f_adj[fi] += a
            f_debt[fi] += v
            dvals.append((v, r.symbol))
        if not dvals:
            return None
        health = adj / unh if unh > 0 else float("inf")
        cvals.sort(reverse=True)
        dvals.sort(reverse=True)
        return Loan(o.addr, health, debt, coll, adj, unh, cvals[0][1] if cvals else "-", dvals[0][1],
                    [s for _, s in cvals], [s for _, s in dvals], o.eg, tuple(f_unh), tuple(f_adj), tuple(f_debt))

    def loans(self, price_mode: str = "oracle") -> list[Loan]:
        out = []
        for o in self.obligations.values():
            ln = self.loan(o, price_mode)
            if ln is not None:
                out.append(ln)
        return out
