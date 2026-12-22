"""Byte layouts of the Kamino Lend (klend) accounts this tool reads, and the Scope price oracle.

Offsets were taken from the klend program's account structs and checked against the program's own
stored health values on mainnet (see README, "Verification"). Only the fields needed for health math are decoded.
"""
from __future__ import annotations

import struct

from .rpc import b58encode

KLEND = "KLend2g3cP87fffoy8q1mQqGKjrxjC8boSyAYavgmjD"
MAIN_MARKET = "7u3HeHxYDLhnCoErrtycNokbQYbWGzLs6JSDqGAv5PfF"
RESERVE_SIZE = 8624
OBLIGATION_SIZE = 3344
SF = float(1 << 60)          # klend stores many values as fixed point with 60 fractional bits
ZERO32 = bytes(32)

# Obligation: we fetch only bytes [16, 2288) (dataSlice); offsets below are relative to byte 16.
O_BASE, O_LEN = 16, 2288 - 16
O_SLOT = 0                             # last_update.slot
O_DEP, O_DEP_STRIDE, O_DEP_N = 96 - 16, 136, 8       # deposits: reserve(32) + deposited_amount u64 (cTokens) ...
O_BOR, O_BOR_STRIDE, O_BOR_N = 1208 - 16, 200, 5     # borrows: reserve(32) + cumulative rate (32) ... borrowed_amount_sf @ +88
O_ST_BFDEBT, O_ST_UNHEALTHY = 2208 - 16, 2256 - 16   # program-stored bf-adjusted debt / unhealthy borrow value (at last refresh)
O_EG = 2285 - 16                       # elevation group id
HAS_DEBT_OFFSET = 2287                 # absolute offset of the has_debt flag (used as a getProgramAccounts filter)

# Reserve bytes that change between snapshots: available liquidity @224, borrowed_amount_sf @232, market price @248,
# its timestamp @264, decimals @272, cumulative borrow rate @296, protocol/referrer fees @344..392, cToken supply @2592.
# The browser's live mode fetches only this range (dataSlice); everything else it needs is static config.
R_STATE_BASE, R_STATE_END = 224, 2600

# Scope OraclePrices account: 8-byte discriminator + 32-byte oracle_mappings pubkey, then DatedPrice[512] of 56 bytes
SCOPE_BASE, SCOPE_STRIDE = 40, 56


def u64(d: bytes, o: int) -> int:
    return int.from_bytes(d[o:o + 8], "little")


def u128(d: bytes, o: int) -> int:
    return int.from_bytes(d[o:o + 16], "little")


class Market:
    """LendingMarket: close factor, liquidation limits and the elevation groups (id -> threshold, max bonus)."""

    def __init__(self, addr: str, d: bytes):
        self.addr = addr
        self.close_factor = (d[126] or 20) / 100
        self.min_full_liquidation_usd = u64(d, 128)
        self.max_liquidatable_at_once_usd = u64(d, 136)
        self.elevation_groups: dict[int, tuple[float, int]] = {}
        for i in range(32):
            o = 200 + i * 72                    # ElevationGroup: max_bonus_bps u16, id u8, ltv u8, liq_threshold u8 ...
            gid = d[o + 2]
            if gid:
                self.elevation_groups[gid] = (d[o + 4] / 100, d[o] | d[o + 1] << 8)


class Reserve:
    """One lending pool (asset) in the market."""

    def __init__(self, addr: str, d: bytes):
        self.addr = addr
        self.symbol = d[5032:5064].rstrip(b"\0").decode(errors="replace") or addr[:6]
        self.mint = b58encode(d[128:160])
        self.decimals = u64(d, 272)
        self.scale = 10 ** self.decimals
        self.stored_price = u128(d, 248) / SF          # price written by the last refresh_reserve
        self.stored_price_ts = u64(d, 264)
        self.cum_borrow_rate = int.from_bytes(d[296:328], "little")
        borrowed = (u128(d, 232) - u128(d, 344) - u128(d, 360) - u128(d, 376)) / SF   # minus protocol/referrer fees
        total_liquidity = u64(d, 224) + borrowed
        c_supply = u64(d, 2592)
        self.liq_per_ctoken = total_liquidity / c_supply if c_supply else 1.0     # cToken -> underlying exchange rate
        self.liq_threshold = d[4873] / 100
        self.min_bonus_bps = d[4874] | d[4875] << 8
        self.max_bonus_bps = d[4876] | d[4877] << 8
        self.borrow_factor = u64(d, 5008) / 100 or 1.0
        # token_info.scope_configuration: price account + chain of up to 4 entries multiplied together
        self.scope_feed = b58encode(d[5112:5144])
        self.scope_chain = [x for x in (int.from_bytes(d[5144 + 2 * i:5146 + 2 * i], "little") for i in range(4))
                            if x != 65535]
        if d[5112:5144] == ZERO32:
            self.scope_chain = []


class Obligation:
    """A borrower's position: deposits (collateral) and borrows (debt)."""
    __slots__ = ("addr", "slot", "eg", "deps", "bors", "stored_ratio")

    def __init__(self, addr: str, s: bytes):
        self.addr = addr
        self.slot = u64(s, O_SLOT)
        self.eg = s[O_EG]
        self.deps = []      # (reserve, cToken amount)
        for i in range(O_DEP_N):
            o = O_DEP + i * O_DEP_STRIDE
            r = s[o:o + 32]
            if r != ZERO32:
                amt = u64(s, o + 32)
                if amt:
                    self.deps.append((b58encode(r), amt))
        self.bors = []      # (reserve, borrowed amount incl. interest at last refresh, cumulative rate at last refresh)
        for i in range(O_BOR_N):
            o = O_BOR + i * O_BOR_STRIDE
            r = s[o:o + 32]
            if r != ZERO32:
                amt = u128(s, o + 88) / SF
                if amt:
                    self.bors.append((b58encode(r), amt, int.from_bytes(s[o + 32:o + 64], "little")))
        un = u128(s, O_ST_UNHEALTHY)
        self.stored_ratio = u128(s, O_ST_BFDEBT) / un if un else None


def scope_entry(d: bytes, i: int):
    """-> (price or None, last updated slot, unix timestamp) of DatedPrice i."""
    o = SCOPE_BASE + SCOPE_STRIDE * i
    if len(d) < o + 32:
        return None, 0, 0
    val, exp, slot, ts = struct.unpack_from("<QQQQ", d, o)
    return (val / 10 ** exp if val and exp <= 30 else None), slot, ts
