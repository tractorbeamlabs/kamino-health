"""Turn per-loan health into the public JSON snapshot (schema "kamino-health/1", documented in README)."""
from __future__ import annotations

import collections
import time

from .health import FAMILIES, Loan, MarketState, correlated, family
from .layout import O_BASE, O_LEN, R_STATE_BASE, R_STATE_END

SCHEMA = "kamino-health/1"
# RPC the visitor's browser uses for live mode. It must accept browser (CORS) requests without an API key:
# api.mainnet-beta.solana.com answers 403 to any request that carries a web Origin, so it cannot be used here.
LIVE_RPC = "https://solana-rpc.publicnode.com"
LIVE_CADENCE_S = {"prices": 10, "obligations": 15, "reserves": 60}
LIVE_MAX_ACCOUNTS = 10   # accounts per getMultipleAccounts call that the live RPC accepts (PublicNode: 10, no batching)
BANDS = [  # (label, min distance, max distance) - distance = 1 - health
    ("liquidatable now", None, 0.0),
    ("0-1%", 0.0, 0.01),
    ("1-2%", 0.01, 0.02),
    ("2-5%", 0.02, 0.05),
    ("5-10%", 0.05, 0.10),
    ("10-20%", 0.10, 0.20),
    ("over 20%", 0.20, None),
]
WITHIN = (0.01, 0.02, 0.05, 0.10)
SHOCKS = (5, 10, 15, 20, 30, 40, 50)
SCENARIOS = [("SOL (incl. LSTs)", ("SOL", "LST")), ("BTC", ("BTC",)), ("ETH", ("ETH",)),
             ("LSTs depeg vs SOL", ("LST",)), ("SOL+BTC+ETH", ("SOL", "LST", "BTC", "ETH"))]


def band_of(distance: float) -> str:
    if distance <= 0:
        return "liquidatable now"
    for label, lo, hi in BANDS[1:]:
        if distance <= (hi if hi is not None else float("inf")):
            return label
    return BANDS[-1][0]


def stressed_health(ln: Loan, mult: tuple) -> float:
    unh = sum(u * m for u, m in zip(ln.f_unh, mult))
    adj = sum(a * m for a, m in zip(ln.f_adj, mult))
    return adj / unh if unh > 0 else float("inf")


def r2(x: float) -> float:
    return round(x, 2)


def live_config(state: MarketState, obligations: list[str], rpc_url: str = LIVE_RPC) -> dict:
    """Everything the browser needs to re-read the tracked loans and the prices from chain and recompute health with
    the same math as health.py (web/assets/health.js): which accounts and byte ranges to fetch, and the static
    reserve config (thresholds, borrow factors, Scope price chains) that the sliced reads do not include."""
    feeds = sorted({r.scope_feed for r in state.reserves.values() if r.scope_chain})
    egs = state.market.elevation_groups if state.market else {}
    return {
        "rpc": rpc_url,
        "commitment": "confirmed",
        "cadence_s": dict(LIVE_CADENCE_S),
        "max_accounts_per_request": LIVE_MAX_ACCOUNTS,
        "obligation_slice": {"offset": O_BASE, "length": O_LEN},
        "reserve_slice": {"offset": R_STATE_BASE, "length": R_STATE_END - R_STATE_BASE},
        "scope_feeds": feeds,
        "elevation_groups": {str(k): v[0] for k, v in sorted(egs.items())},
        "reserves": {addr: {"symbol": r.symbol, "liquidation_threshold": r.liq_threshold,
                            "borrow_factor": r.borrow_factor,
                            "scope_feed": feeds.index(r.scope_feed) if r.scope_chain else None,
                            "scope_chain": list(r.scope_chain)}
                     for addr, r in sorted(state.reserves.items())},
        "obligations": obligations,
    }


def build(state: MarketState, label: str, min_debt: float = 10.0, big_loan: float = 1000.0, top_n: int = 25,
          live_rpc: str | None = LIVE_RPC) -> dict:
    all_loans = state.loans("oracle")
    loans = [ln for ln in all_loans if ln.debt >= min_debt]
    dust = len(all_loans) - len(loans)

    # ---- distance bands
    bands = {b[0]: {"loans": 0, "debt_usd": 0.0, "collateral_usd": 0.0} for b in BANDS}
    for ln in loans:
        b = bands[band_of(ln.distance)]
        b["loans"] += 1
        b["debt_usd"] += ln.debt
        b["collateral_usd"] += ln.coll
    band_rows = [{"label": lab, "min_distance": lo, "max_distance": hi, "loans": bands[lab]["loans"],
                  "debt_usd": r2(bands[lab]["debt_usd"]), "collateral_usd": r2(bands[lab]["collateral_usd"])}
                 for lab, lo, hi in BANDS]
    within = []
    for w in WITHIN:   # cumulative, not counting loans that are already liquidatable
        sel = [ln for ln in loans if 0 < ln.distance <= w]
        within.append({"within_pct": round(w * 100), "loans": len(sel), "debt_usd": r2(sum(ln.debt for ln in sel)),
                       "correlated_debt_usd": r2(sum(ln.debt for ln in sel if correlated(ln.main_coll, ln.main_debt))),
                       "collateral_usd": r2(sum(ln.coll for ln in sel))})

    liq_now = [ln for ln in loans if ln.distance <= 0]
    underwater = [ln for ln in loans if ln.debt > ln.coll]     # debt exceeds collateral: potential bad debt

    # ---- by asset pair (largest collateral asset -> largest debt asset)
    pairs = collections.defaultdict(lambda: {"loans": 0, "debt_usd": 0.0, "liquidatable_usd": 0.0,
                                             "within_2pct_usd": 0.0, "within_5pct_usd": 0.0, "within_10pct_usd": 0.0})
    for ln in loans:
        p = pairs[(ln.main_coll, ln.main_debt)]
        p["loans"] += 1
        p["debt_usd"] += ln.debt
        if ln.distance <= 0:
            p["liquidatable_usd"] += ln.debt
        else:
            for w, k in ((0.02, "within_2pct_usd"), (0.05, "within_5pct_usd"), (0.10, "within_10pct_usd")):
                if ln.distance <= w:
                    p[k] += ln.debt
    pair_rows = sorted(({"collateral": c, "debt": d, "correlated": correlated(c, d), **{k: (r2(v) if isinstance(v, float) else v) for k, v in p.items()}}
                        for (c, d), p in pairs.items()), key=lambda x: (-x["within_10pct_usd"] - x["liquidatable_usd"], -x["debt_usd"]))
    pair_rows = [p for p in pair_rows if p["within_10pct_usd"] or p["liquidatable_usd"]][:20]

    # ---- biggest at-risk loans
    risky = sorted((ln for ln in loans if ln.debt >= big_loan and ln.distance <= 0.10), key=lambda ln: ln.distance)
    top = [{"obligation": ln.addr, "health": round(ln.health, 5), "distance_pct": round(ln.distance * 100, 3),
            "debt_usd": r2(ln.debt), "collateral_usd": r2(ln.coll),
            "ltv": round(ln.debt / ln.coll, 4) if ln.coll else None,
            "liquidation_ltv": round(ln.unhealthy / ln.coll, 4) if ln.coll else None,
            "collateral_assets": ln.coll_assets, "debt_assets": ln.debt_assets, "elevation_group": ln.eg,
            "correlated": correlated(ln.main_coll, ln.main_debt)}
           for ln in risky[:top_n]]
    biggest = sorted((ln for ln in loans if 0 < ln.distance <= 0.05), key=lambda ln: -ln.debt)[:10]
    biggest_rows = [{"obligation": ln.addr, "distance_pct": round(ln.distance * 100, 3), "debt_usd": r2(ln.debt),
                     "collateral_assets": ln.coll_assets, "debt_assets": ln.debt_assets,
                     "correlated": correlated(ln.main_coll, ln.main_debt)} for ln in biggest]

    # ---- stress table: debt that becomes liquidatable if a family's price falls X% (others unchanged)
    base_liq = {ln.addr for ln in liq_now}
    scenarios = []
    for name, fams in SCENARIOS:
        rows = []
        for s in SHOCKS:
            mult = tuple(1 - s / 100 if f in fams else 1.0 for f in FAMILIES)
            n = d = nn = nd = 0.0
            for ln in loans:
                if stressed_health(ln, mult) >= 1.0:
                    sd = sum(x * m for x, m in zip(ln.f_debt, mult))   # debt valued at the shocked prices
                    n += 1
                    d += sd
                    if ln.addr not in base_liq:
                        nn += 1
                        nd += sd
            rows.append({"drop_pct": s, "loans": int(n), "debt_usd": r2(d), "new_loans": int(nn), "new_debt_usd": r2(nd)})
        scenarios.append({"name": name, "families": list(fams), "rows": rows})

    # ---- reserves / prices used
    res_rows = []
    for addr, r in sorted(state.reserves.items(), key=lambda kv: kv[1].symbol.lower()):
        age = state.price_age.get(addr)
        res_rows.append({"reserve": addr, "symbol": r.symbol, "family": family(r.symbol),
                         "price_usd": state.prices.get(addr), "price_source": state.price_src.get(addr),
                         "price_age_s": round(age) if age is not None else None,
                         "liquidation_threshold": r.liq_threshold, "borrow_factor": r.borrow_factor})

    now = time.time()
    return {
        "schema": SCHEMA,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "ts": round(now),
        "slot": state.slot,
        "market": {"address": state.market_addr, "label": label, "program": "KLend2g3cP87fffoy8q1mQqGKjrxjC8boSyAYavgmjD"},
        "price_source": "Scope oracle entries configured on each reserve (fallback: price stored on the reserve)",
        "params": {"min_debt_usd": min_debt, "big_loan_usd": big_loan, "distance": "1 - health; health = "
                   "borrow-factor-adjusted debt / liquidation-threshold-weighted collateral"},
        "totals": {
            "loans": len(loans), "loans_below_min_debt": dust,
            "debt_usd": r2(sum(ln.debt for ln in loans)), "collateral_usd": r2(sum(ln.coll for ln in loans)),
            "liquidatable_now": {"loans": len(liq_now), "debt_usd": r2(sum(ln.debt for ln in liq_now))},
            "underwater": {"loans": len(underwater), "debt_usd": r2(sum(ln.debt for ln in underwater)),
                           "shortfall_usd": r2(sum(ln.debt - ln.coll for ln in underwater))},
        },
        "bands": band_rows,
        "within": within,
        "by_pair": pair_rows,
        "top_loans": top,
        "biggest_near_line": biggest_rows,
        "stress": {"shocks_pct": list(SHOCKS), "note": "the named assets fall in USD, everything else unchanged; SOL "
                   "includes liquid-staking tokens (LSTs), BTC includes wrapped BTC; the depeg row moves LSTs only", "scenarios": scenarios},
        "reserves": res_rows,
        **({"live": live_config(state, list(dict.fromkeys([x["obligation"] for x in top] +
                                                          [x["obligation"] for x in biggest_rows])), live_rpc)}
           if live_rpc else {}),
    }
