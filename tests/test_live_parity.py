"""Shared-fixture tests: real mainnet account bytes (tests/fixtures/live_parity.json) decoded and scored by the
Python code must still give the stored expected results. tests/test_health_js.mjs checks web/assets/health.js
against the same expected values, so the two implementations cannot drift apart silently."""
import base64
import json
import math
import os
import unittest
from unittest import mock

from kamino_health.health import MarketState
from kamino_health.layout import Market, Obligation, Reserve
from kamino_health.snapshot import live_config

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "live_parity.json")


class FakeRpc:
    def __init__(self, accounts: dict):
        self.accounts = accounts

    def get_multiple(self, keys, data_slice=None, batch=100):
        return {k: self.accounts[k] for k in keys if k in self.accounts}


def load_state(fx: dict) -> MarketState:
    raw = lambda s: base64.b64decode(s)
    st = MarketState(FakeRpc({a: raw(d) for a, d in fx["scope"].items()}), fx["market"]["address"])
    st.market = Market(fx["market"]["address"], raw(fx["market"]["data"]))
    st.reserves = {a: Reserve(a, raw(d)) for a, d in fx["reserves"].items()}
    with mock.patch("kamino_health.health.time.time", return_value=fx["now"]):
        st.load_prices()
    return st


class LiveParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FIXTURE, encoding="utf-8") as f:
            cls.fx = json.load(f)
        cls.st = load_state(cls.fx)

    def test_fixture_has_real_variety(self):
        loans = self.fx["expected"]["loans"]
        real = [v for k, v in loans.items() if not k.startswith("synthetic:") and v]
        self.assertGreaterEqual(len(real), 20)
        self.assertTrue(any(v["eg"] for v in real), "needs an elevation-group loan")
        self.assertTrue(any(len(v["debt_assets"]) > 1 for v in real), "needs a multi-borrow loan")
        self.assertTrue(any(len(v["coll_assets"]) > 2 for v in real), "needs a multi-collateral loan")

    def test_prices(self):
        for a, e in self.fx["expected"]["prices"].items():
            self.assertEqual(self.st.price_src[a], e["source"], a)
            self.assertEqual(self.st.prices[a], e["price"], a)
            self.assertEqual(self.st.price_age[a], e["age"], a)

    def test_loans(self):
        for k, e in self.fx["expected"]["loans"].items():
            ln = self.st.loan(Obligation(k, base64.b64decode(self.fx["obligations"][k])))
            if e is None:
                self.assertIsNone(ln, k)
                continue
            if e["health"] == "inf":
                self.assertTrue(math.isinf(ln.health), k)
            else:
                self.assertEqual(ln.health, e["health"], k)
            for f in ("debt", "coll", "adj_debt", "unhealthy"):
                self.assertEqual(getattr(ln, f), e[f], f"{k} {f}")
            self.assertEqual(ln.coll_assets, e["coll_assets"], k)
            self.assertEqual(ln.debt_assets, e["debt_assets"], k)

    def test_live_config_matches_reserves(self):
        """The config the snapshot publishes for the browser is what the Python math uses."""
        cfg = live_config(self.st, ["x"])
        self.assertEqual(cfg, {**self.fx["live"], "obligations": ["x"]})
        for a, r in self.st.reserves.items():
            c = cfg["reserves"][a]
            self.assertEqual(c["liquidation_threshold"], r.liq_threshold)
            self.assertEqual(c["borrow_factor"], r.borrow_factor)
            self.assertEqual(cfg["scope_feeds"][c["scope_feed"]] if c["scope_feed"] is not None else None,
                             r.scope_feed if r.scope_chain else None)
        self.assertEqual({int(k): v for k, v in cfg["elevation_groups"].items()},
                         {k: v[0] for k, v in self.st.market.elevation_groups.items()})
        self.assertEqual(cfg["obligation_slice"], self.fx["obligation_slice"])


if __name__ == "__main__":
    unittest.main()
