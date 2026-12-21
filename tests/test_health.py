"""Offline tests: decode synthetic accounts built with the documented byte layout and check the health math.
Run: python -m unittest discover -s tests"""
import struct
import unittest

from kamino_health.health import MarketState, correlated, family
from kamino_health.layout import O_BASE, O_LEN, SF, Market, Obligation, Reserve
from kamino_health.rpc import b58decode, b58encode
from kamino_health.snapshot import band_of, stressed_health

SFI = 1 << 60


def reserve_bytes(symbol: str, price: float, decimals: int, thr_pct: int, bf_pct: int, cum: int = SFI) -> bytes:
    d = bytearray(8624)
    d[5032:5032 + len(symbol)] = symbol.encode()
    struct.pack_into("<Q", d, 272, decimals)
    d[248:264] = int(price * SFI).to_bytes(16, "little")
    d[296:328] = cum.to_bytes(32, "little")
    struct.pack_into("<Q", d, 224, 1_000_000)        # available liquidity; no borrows -> 1 cToken = 1 token
    struct.pack_into("<Q", d, 2592, 1_000_000)       # cToken supply
    d[4873] = thr_pct
    struct.pack_into("<Q", d, 5008, bf_pct)
    return bytes(d)


def obligation_slice(deps, bors, eg=0) -> bytes:
    """deps: [(reserve_pubkey_bytes, ctoken_amount)], bors: [(reserve_pubkey_bytes, amount, cum)] -> bytes [16, 2288)."""
    s = bytearray(O_LEN)
    for i, (r, amt) in enumerate(deps):
        o = 96 - O_BASE + i * 136
        s[o:o + 32] = r
        struct.pack_into("<Q", s, o + 32, amt)
    for i, (r, amt, cum) in enumerate(bors):
        o = 1208 - O_BASE + i * 200
        s[o:o + 32] = r
        s[o + 32:o + 64] = cum.to_bytes(32, "little")
        s[o + 88:o + 104] = int(amt * SFI).to_bytes(16, "little")
    s[2285 - O_BASE] = eg
    return bytes(s)


class T(unittest.TestCase):
    def setUp(self):
        self.k_sol, self.k_usdc = bytes([1] * 32), bytes([2] * 32)
        st = MarketState(rpc=None, market="m")
        m = bytearray(4096)
        m[200 + 2], m[200 + 4] = 1, 90          # elevation group 1: liquidation threshold 90%
        st.market = Market("m", bytes(m))
        st.reserves = {b58encode(self.k_sol): Reserve(b58encode(self.k_sol), reserve_bytes("SOL", 100.0, 9, 80, 100)),
                       b58encode(self.k_usdc): Reserve(b58encode(self.k_usdc), reserve_bytes("USDC", 1.0, 6, 85, 125))}
        st.prices = {a: r.stored_price for a, r in st.reserves.items()}
        self.st = st

    def test_b58(self):
        for b in (b"\0\0abc", bytes(32), bytes(range(32))):
            self.assertEqual(b58decode(b58encode(b)), b)
        self.assertEqual(b58encode(b"\x01"), "2")

    def test_health(self):
        # 10 SOL ($1000) collateral, threshold 80% -> $800 limit; 600 USDC debt x borrow factor 1.25 = $750 -> 0.9375
        o = Obligation("o", obligation_slice([(self.k_sol, 10 * 10 ** 9)], [(self.k_usdc, 600 * 10 ** 6, SFI)]))
        ln = self.st.loan(o)
        self.assertAlmostEqual(ln.debt, 600.0)
        self.assertAlmostEqual(ln.coll, 1000.0)
        self.assertAlmostEqual(ln.health, 0.9375)
        self.assertEqual(band_of(ln.distance), "5-10%")
        # SOL -10%: limit 720, debt 750 -> liquidatable
        mult = tuple(0.9 if f == "SOL" else 1.0 for f in ("SOL", "LST", "BTC", "ETH", "STABLE", "OTHER"))
        self.assertGreater(stressed_health(ln, mult), 1.0)

    def test_interest_and_elevation_group(self):
        # borrow recorded at cumulative rate 1.0, reserve now at 1.1 -> debt grew 10%; eg 1: threshold 90%, bf 1
        res = self.st.reserves[b58encode(self.k_usdc)]
        res.cum_borrow_rate = int(SFI * 1.1)
        o = Obligation("o", obligation_slice([(self.k_sol, 10 * 10 ** 9)], [(self.k_usdc, 600 * 10 ** 6, SFI)], eg=1))
        ln = self.st.loan(o)
        self.assertAlmostEqual(ln.debt, 660.0, places=6)
        self.assertAlmostEqual(ln.health, 660.0 / 900.0, places=6)

    def test_families(self):
        self.assertEqual(family("JitoSOL"), "LST")
        self.assertEqual(family("SOL"), "SOL")
        self.assertEqual(family("cbBTC"), "BTC")
        self.assertEqual(family("USDC"), "STABLE")
        self.assertTrue(correlated("JITOSOL", "SOL"))
        self.assertTrue(correlated("USDT", "USDC"))
        self.assertFalse(correlated("SOL", "USDC"))
        self.assertFalse(correlated("JUP", "JTO"))


if __name__ == "__main__":
    unittest.main()
