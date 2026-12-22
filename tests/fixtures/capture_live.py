"""Capture the shared parity fixture for the Python and JS health math (tests/fixtures/live_parity.json).

  python tests/fixtures/capture_live.py [SNAPSHOT_URL_OR_FILE]

Reads, once, from mainnet: the lending market, every reserve the tracked loans use (whole accounts), both Scope
price accounts and the tracked obligations (the same 16..2288 byte slice the snapshot and live mode fetch), with the
tracked list taken from a published snapshot. A few synthetic edge cases are derived from those real bytes. The
expected results are computed by kamino_health (Python) and stored alongside. tests/test_live_parity.py checks
that Python still reproduces them; tests/test_health_js.mjs checks that web/assets/health.js does too.
Re-run only when the layouts or the math change on purpose. Not run in CI (needs the network).
"""
from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

from kamino_health.health import MarketState  # noqa: E402
from kamino_health.layout import (MAIN_MARKET, O_BASE, O_BOR, O_BOR_STRIDE, O_DEP, O_EG, O_LEN, Market,  # noqa: E402
                                  Obligation, Reserve)
from kamino_health.rpc import Rpc  # noqa: E402
from kamino_health.snapshot import live_config  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "live_parity.json")
SNAPSHOT = "https://tractorbeamlabs.github.io/kamino-health/data/latest.json"


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def loan_dict(ln) -> dict | None:
    if ln is None:
        return None
    # JSON has no infinity: a loan with debt and no weighted collateral is stored as the string "inf"
    return {"health": ln.health if ln.health != float("inf") else "inf", "debt": ln.debt, "coll": ln.coll, "adj_debt": ln.adj_debt, "unhealthy": ln.unhealthy,
            "coll_assets": ln.coll_assets, "debt_assets": ln.debt_assets, "eg": ln.eg}


def expected(st: MarketState, obligations: dict) -> dict:
    return {k: loan_dict(st.loan(Obligation(k, v))) for k, v in obligations.items()}


def synthetic(real: dict, st: MarketState) -> dict:
    """Edge cases built from real obligation bytes (keys start with 'synthetic:')."""
    out = {}
    plain = next(v for v in real.values() if v[O_EG - O_BASE] == 0 and len(Obligation("x", v).bors) >= 1)
    multi = max(real.values(), key=lambda v: len(Obligation("x", v).deps) + len(Obligation("x", v).bors))
    eg_id = min(st.market.elevation_groups)

    s = bytearray(plain)
    s[O_EG - O_BASE] = eg_id                       # elevation group override: group threshold, borrow factor 1
    out["synthetic:elevation-group"] = bytes(s)
    s = bytearray(plain)
    s[O_EG - O_BASE] = 250                         # group id the market does not define -> reserve parameters
    out["synthetic:unknown-group"] = bytes(s)
    s = bytearray(multi)
    o = O_BOR - O_BASE
    s[o + 32:o + 64] = bytes(32)                   # cumulative rate 0 at last refresh -> no accrual (ratio 1.0)
    out["synthetic:zero-cum-rate"] = bytes(s)
    s = bytearray(multi)
    o = O_DEP - O_BASE
    s[o:o + 32] = bytes([9] * 32)                  # deposit in a reserve outside the market -> skipped
    out["synthetic:unknown-reserve"] = bytes(s)
    s = bytearray(plain)
    for i in range(5):                             # no borrows -> not a loan (None)
        o = O_BOR - O_BASE + i * O_BOR_STRIDE
        s[o:o + O_BOR_STRIDE] = bytes(O_BOR_STRIDE)
    out["synthetic:no-debt"] = bytes(s)
    s = bytearray(plain)
    for i in range(8):                             # debt but no collateral -> health = inf
        o = O_DEP - O_BASE + i * 136
        s[o:o + 32] = bytes(32)
    out["synthetic:no-collateral"] = bytes(s)
    return out


def main() -> None:
    src = sys.argv[1] if len(sys.argv) > 1 else SNAPSHOT
    if src.startswith("http"):
        with urllib.request.urlopen(urllib.request.Request(src, headers={"User-Agent": "kamino-health/0.1"})) as r:
            snap = json.load(r)
    else:
        snap = json.load(open(src, encoding="utf-8"))
    tracked = list(dict.fromkeys([x["obligation"] for x in snap["top_loans"]] +
                                 [x["obligation"] for x in snap["biggest_near_line"]]))
    rpc = Rpc(os.getenv("KAMINO_RPC_URL") or "https://api.mainnet-beta.solana.com")
    st = MarketState(rpc, MAIN_MARKET)
    acc = rpc.get_multiple([MAIN_MARKET])
    market_bytes = acc[MAIN_MARKET]
    st.market = Market(MAIN_MARKET, market_bytes)
    real = rpc.get_multiple(tracked, data_slice={"offset": O_BASE, "length": O_LEN})
    used = sorted({ra for v in real.values() for ra, *_ in Obligation("x", v).deps + Obligation("x", v).bors})
    raw_res = rpc.get_multiple(used)
    st.reserves = {a: Reserve(a, d) for a, d in raw_res.items()}
    feeds = sorted({r.scope_feed for r in st.reserves.values() if r.scope_chain})
    scope = rpc.get_multiple(feeds)
    slot = rpc.call("getSlot", [{"commitment": "confirmed"}])
    now = time.time()
    with mock.patch("kamino_health.health.time.time", return_value=now):
        st.load_prices()
    obligations = {k: real[k] for k in tracked if k in real}
    obligations.update(synthetic(obligations, st))
    fx = {
        "about": "Real Kamino Lend accounts captured from mainnet for the Python/JS parity tests; see capture_live.py.",
        "captured_slot": slot,
        "now": now,
        "market": {"address": MAIN_MARKET, "data": b64(market_bytes)},
        "reserves": {a: b64(d) for a, d in sorted(raw_res.items())},
        "scope": {a: b64(d) for a, d in sorted(scope.items())},
        "obligation_slice": {"offset": O_BASE, "length": O_LEN},
        "obligations": {k: b64(v) for k, v in obligations.items()},
        "live": live_config(st, tracked),
        "expected": {
            "prices": {a: {"price": st.prices[a], "source": st.price_src[a], "age": st.price_age[a]}
                       for a in sorted(st.reserves)},
            "loans": expected(st, obligations),
        },
    }
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(fx, f, indent=0)
        f.write("\n")
    n = sum(1 for v in fx["expected"]["loans"].values() if v)
    print(f"wrote {OUT}: {len(obligations)} obligations ({n} with debt), {len(raw_res)} reserves, "
          f"{len(scope)} Scope accounts, slot {slot}")


if __name__ == "__main__":
    main()
