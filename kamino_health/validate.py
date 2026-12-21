"""Independent cross-check: our health vs Kamino's own public API (api.kamino.finance).

The API's obligation metrics history has one point per day (00:00 UTC) with "refreshed" stats computed by Kamino's
SDK. Loans that changed since that point (deposit/borrow/repay) or whose prices moved will differ; for the rest the
two numbers should agree closely (we saw |diff| <= 0.0013, most within 0.0001, on 2026-12-21).
"""
from __future__ import annotations

import json
import time
import urllib.request

from .health import MarketState

API = "https://api.kamino.finance/kamino-market/{m}/obligations/{o}/metrics/history?env=mainnet-beta"


def kamino_health(market: str, obligation: str):
    req = urllib.request.Request(API.format(m=market, o=obligation), headers={"User-Agent": "kamino-health/0.1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        hist = json.load(r).get("history") or []
    if not hist:
        return None, None, None
    s = hist[-1]["refreshedStats"]
    lim = float(s["borrowLiquidationLimit"])
    return (float(s["userTotalBorrowBorrowFactorAdjusted"]) / lim if lim else None), float(s["userTotalBorrow"]), \
        hist[-1]["timestamp"]


def run(state: MarketState, n: int = 20, min_debt: float = 1000.0) -> list[dict]:
    """Sample: the largest loans plus the loans closest to the line; one API call per loan (0.5 s apart)."""
    loans = [ln for ln in state.loans() if ln.debt >= min_debt]
    sample, seen = [], set()
    for ln in sorted(loans, key=lambda x: -x.debt)[:n // 2] + sorted(loans, key=lambda x: x.distance)[:n - n // 2]:
        if ln.addr not in seen:
            seen.add(ln.addr)
            sample.append(ln)
    rows = []
    for ln in sample:
        try:
            kh, kdebt, ts = kamino_health(state.market_addr, ln.addr)
        except Exception as e:  # noqa: BLE001 - report and continue
            rows.append({"obligation": ln.addr, "error": str(e)[:100]})
            continue
        # a loan whose debt changed by more than 1% since Kamino's data point is not comparable
        changed = kdebt is not None and ln.debt and abs(kdebt / ln.debt - 1) > 0.01
        rows.append({"obligation": ln.addr, "ours": round(ln.health, 5), "kamino": round(kh, 5) if kh else None,
                     "diff": round(ln.health - kh, 5) if kh else None, "debt_ours": round(ln.debt),
                     "debt_kamino": round(kdebt) if kdebt else None, "kamino_ts": ts, "position_changed": changed})
        time.sleep(0.5)
    return rows
