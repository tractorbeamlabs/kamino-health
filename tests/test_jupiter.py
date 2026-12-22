"""Offline tests for the Jupiter Lend prototype: account decoding, tick math, the simulated oracle call and health."""
import base64
import struct
import unittest

from kamino_health import jupiter as j
from kamino_health.rpc import b58decode, b58encode

K1 = b58encode(bytes(range(1, 33)))
K2 = b58encode(bytes(range(33, 65)))


def position_bytes(vault=4, nft=99, supply_only=0, tick=-200, tick_id=3, supply=10 ** 12, dust=0):
    return (j.D_POSITION + struct.pack("<HI", vault, nft) + bytes(32) + bytes([supply_only])
            + struct.pack("<iIQQ", tick, tick_id, supply, dust))


class TickMath(unittest.TestCase):
    def test_ratio(self):
        self.assertEqual(j.ratio_at_tick(0), 1.0)
        self.assertAlmostEqual(j.ratio_at_tick(1), 1.0015)
        self.assertAlmostEqual(j.ratio_at_tick(-100) * j.ratio_at_tick(100), 1.0)
        # the program's MIN/MAX ratio constants (X48 fixed point) bracket the float value
        self.assertAlmostEqual(j.ratio_at_tick(16383) * 2 ** 48 / 13002088133096036565414295, 1.0, places=6)


class Decoding(unittest.TestCase):
    def test_position(self):
        d = position_bytes()
        self.assertEqual(len(d), 71)
        p = j.parse_position("addr", d)
        self.assertEqual((p["vault_id"], p["nft_id"], p["tick"], p["tick_id"], p["supply_raw"]), (4, 99, -200, 3, 10 ** 12))

    def test_config(self):
        d = (j.D_VAULT_CONFIG + struct.pack("<Hhh5HBB", 7, 0, 0, 800, 900, 950, 50, 100, 0, 1)
             + b58decode(K1) + bytes(32) * 3 + b58decode(K2) + bytes(range(65, 97)) + b"\x01")
        self.assertEqual(len(d), 219)
        c = j.parse_config(d)
        self.assertEqual((c["vault_id"], c["liquidation_threshold"], c["liquidation_max_limit"], c["oracle"]),
                         (7, 900, 950, K1))
        self.assertEqual(c["supply_token"], K2)

    def test_oracle(self):
        src = lambda k, t: b58decode(k) + b"\x00" + (1).to_bytes(16, "little") * 2 + bytes([t])  # noqa: E731
        d = j.D_ORACLE + struct.pack("<HI", 36, 2) + src(K1, 0) + src(K2, 4) + bytes(66 * 2) + b"\x01"
        self.assertEqual(len(d), 279)
        self.assertEqual(j.parse_oracle(d), (36, [K1, K2]))


class OracleCall(unittest.TestCase):
    def test_tx_layout(self):
        raw = base64.b64decode(j.oracle_view_tx(K1, 36, [K2]))
        self.assertEqual(raw[0], 1)                 # one (empty) signature
        msg = raw[65:]
        self.assertEqual(msg[:3], bytes([1, 0, 3]))  # 1 signer, 3 read-only unsigned accounts
        self.assertEqual(msg[3], 4)                  # payer, oracle, source, program
        self.assertTrue(msg.endswith(j.IX_RATE_LIQUIDATE + struct.pack("<H", 36)))


class Health(unittest.TestCase):
    def jl(self, rate):
        x = j.JupiterLend(rpc=None)
        x.vaults[("Main", 4)] = {"supply_token": "C", "borrow_token": "D", "oracle_rate": rate, "rate_source": "oracle",
                                 "supply_ex": 10 ** 12, "borrow_ex": 10 ** 12, "liquidation_threshold": 900,
                                 "liquidation_max_limit": 950}
        x.usd, x.symbols = {"C": 100.0, "D": 1.0}, {"C": "SOL", "D": "USDC"}
        return x

    def test_health_matches_definition(self):
        x = self.jl(100 * j.RATE_PRECISION)      # 1 collateral = 100 debt
        x.positions = [{**j.parse_position("p", position_bytes(tick=3000, supply=10 ** 9)), "market": "Main"}]
        ln = x.loans()[0]
        ratio = 1.0015 ** 3000                   # ~89.9 debt per collateral
        self.assertAlmostEqual(ln["health"], ratio / (100 * 0.9), places=6)
        self.assertAlmostEqual(ln["debt"], ratio * 1.0, delta=0.01)
        self.assertAlmostEqual(ln["coll"], 100.0)
        self.assertFalse(ln["affected_by_liquidation"])

    def test_liquidated_tick_is_flagged(self):
        x = self.jl(100 * j.RATE_PRECISION)
        x.positions = [{**j.parse_position("p", position_bytes(tick=3000, tick_id=1)), "market": "Main"}]
        x.ticks[("Main", 4, 3000)] = (0, 2, 0)   # tick reused after a liquidation: total_ids > position's tick_id
        self.assertTrue(x.loans()[0]["affected_by_liquidation"])

    def test_snapshot_builds(self):
        x = self.jl(100 * j.RATE_PRECISION)
        x.positions = [{**j.parse_position(f"p{i}", position_bytes(nft=i, tick=t, supply=10 ** 10)), "market": "Main"}
                       for i, t in enumerate((2900, 3000, 3020, 3030))]
        s = j.build(x)
        self.assertEqual(s["schema"], j.SCHEMA)
        self.assertEqual(s["totals"]["loans"], 4)
        self.assertEqual(sum(b["loans"] for b in s["bands"]), 4)


if __name__ == "__main__":
    unittest.main()
