"""Jupiter Lend (Borrow vaults) loan health - read-only prototype.

How Jupiter Lend stores loans (from its published Anchor IDL and the open program source):
  * Each borrow vault is one collateral token and one debt token. VaultConfig holds the liquidation threshold
    (3 decimals, 900 = 90%), the max limit and the oracle; VaultState holds the vault exchange prices (1e12).
  * Each loan is a Position account: its collateral ("supply", raw, scaled to 9 decimals) and a tick. The debt is
    implied by the tick: raw_debt = 1.0015^tick * raw_collateral (minus a stored dust amount).
  * Each Tick account holds the total raw debt at that tick. When a tick is liquidated, its positions move into
    liquidation "branches"; positions in such ticks are reported separately (their exact post-liquidation state needs
    the branch history, see `affected_by_liquidation`).
  * The oracle program returns, per vault, the debt-per-collateral price in 1e15 precision. We ask it through a
    *simulated* call of its view instruction `get_exchange_rate_liquidate` (exactly what Jupiter's own SDK does):
    nothing is signed or sent. Some oracles only work when a fresh Pyth price is posted in the same transaction
    (error 6001) or need extra accounts (6003); for those we fall back to Jupiter's public price API and say so.

Liquidation condition (programs/vaults/src/utils/liquidate.rs):
  debt_per_col  = oracle_rate * vault_supply_ex_price / vault_borrow_ex_price
  threshold     = debt_per_col / 1e15 * liquidation_threshold / 1000
  a position is liquidatable when 1.0015^tick > threshold.
We report health = 1.0015^tick / threshold and distance = 1 - health (the same definition as the Kamino snapshot).
"""
from __future__ import annotations

import base64
import collections
import json
import logging
import struct
import time
import urllib.request

from .health import FAMILIES, correlated, family
from .rpc import Rpc, b58decode, b58encode
from .snapshot import BANDS, SHOCKS, SCENARIOS, WITHIN, band_of, r2

log = logging.getLogger("kamino_health.jupiter")

SCHEMA = "jupiter-lend-health/1"
VAULTS_PROGRAM = "jupr81YtYssSyPt8jbnGuiWon5f6x9TcDEFxYe3Bdzi"
# Jupiter Lend markets: (label, Vaults program). The Ethena market is a separate deployment (from @jup-ag/lend-read).
MARKETS = [("Main", VAULTS_PROGRAM), ("Ethena", "jupo974WCqAUMD3RtpayTap1me7StQCWtEkBbDb6Ba3")]
ORACLE_PROGRAM = "jupnw4B6Eqs7ft6rxpzYLJZYSnrpRgPcr589n5Kv4oc"
# Fee payer for *simulated* oracle view calls only (simulateTransaction with sigVerify off; nothing is ever signed or
# sent). Any existing system account works; this is Jupiter Lend's public governance multisig address.
SIM_PAYER = "HqPrpa4ESBDnRHRWaiYtjv4xe93wvCS9NNZtDwR89cVa"
PRICE_API = "https://lite-api.jup.ag/price/v3?ids="
TOKEN_API = "https://lite-api.jup.ag/tokens/v2/search?query="

# Anchor account discriminators (target/idl/vaults.json)
D_VAULT_CONFIG = bytes([99, 86, 43, 216, 184, 102, 119, 77])
D_VAULT_STATE = bytes([228, 196, 82, 165, 98, 210, 235, 152])
D_VAULT_META = bytes([248, 177, 244, 93, 67, 19, 117, 57])
D_POSITION = bytes([170, 188, 143, 228, 122, 64, 247, 208])
D_TICK = bytes([176, 94, 67, 247, 133, 173, 7, 115])
D_ORACLE = bytes([139, 194, 131, 179, 140, 179, 229, 244])
IX_RATE_LIQUIDATE = bytes([228, 169, 73, 39, 91, 82, 27, 5])

EX_PRECISION = 10 ** 12
RATE_PRECISION = 10 ** 15
RAW_DECIMALS = 9
MIN_TICK = -16383


def ratio_at_tick(tick: int) -> float:
    """1.0015^tick (the program uses the same value in X48 fixed point)."""
    return 1.0015 ** tick


# ---------------------------------------------------------------- account decoding
def parse_config(d: bytes) -> dict:
    vid, = struct.unpack_from("<H", d, 8)
    cf, lt, lml, wg, pen = struct.unpack_from("<5H", d, 14)
    return {"vault_id": vid, "collateral_factor": cf, "liquidation_threshold": lt, "liquidation_max_limit": lml,
            "liquidation_penalty": pen, "vault_type": d[25], "oracle": b58encode(d[26:58]),
            "oracle_program": b58encode(d[122:154]),
            "supply_token": b58encode(d[154:186]), "borrow_token": b58encode(d[186:218])}


def parse_state(d: bytes) -> dict:
    vid, = struct.unpack_from("<H", d, 8)
    total_supply, total_borrow = struct.unpack_from("<QQ", d, 23)
    total_positions, = struct.unpack_from("<I", d, 39)
    v_sup_ex, v_bor_ex = struct.unpack_from("<QQ", d, 99)
    last_update, = struct.unpack_from("<Q", d, 119)
    return {"vault_id": vid, "topmost_tick": struct.unpack_from("<i", d, 11)[0], "total_supply_raw": total_supply,
            "total_borrow_raw": total_borrow, "total_positions": total_positions,
            "supply_ex": v_sup_ex, "borrow_ex": v_bor_ex, "last_update": last_update}


def parse_meta(d: bytes) -> dict:
    return {"vault_id": struct.unpack_from("<H", d, 8)[0], "supply_decimals": d[42], "borrow_decimals": d[43]}


def parse_tick(d: bytes) -> tuple:
    vid, = struct.unpack_from("<H", d, 8)
    tick, = struct.unpack_from("<i", d, 10)
    total_ids, = struct.unpack_from("<I", d, 15)
    raw_debt, = struct.unpack_from("<Q", d, 19)
    return vid, tick, d[14], total_ids, raw_debt


def parse_position(addr: str, d: bytes) -> dict:
    vid, nft = struct.unpack_from("<HI", d, 8)
    tick, tick_id = struct.unpack_from("<iI", d, 47)
    supply, dust = struct.unpack_from("<QQ", d, 55)
    return {"addr": addr, "vault_id": vid, "nft_id": nft, "supply_only": d[46], "tick": tick, "tick_id": tick_id,
            "supply_raw": supply, "dust_raw": dust}


def parse_oracle(d: bytes) -> tuple[int, list[str]]:
    nonce, n = struct.unpack_from("<HI", d, 8)
    off, srcs = 14, []
    for _ in range(n):
        srcs.append(b58encode(d[off:off + 32]))
        off += 66   # pubkey + invert(1) + multiplier(16) + divisor(16) + source_type(1)
    return nonce, srcs


# ---------------------------------------------------------------- oracle view call (simulated, never sent)
def _cu16(n: int) -> bytes:
    out = b""
    while True:
        b, n = n & 0x7F, n >> 7
        if n:
            out += bytes([b | 0x80])
        else:
            return out + bytes([b])


def oracle_view_tx(oracle: str, nonce: int, sources: list[str], payer: str = SIM_PAYER,
                   program: str = ORACLE_PROGRAM) -> str:
    """Unsigned legacy transaction calling oracle.get_exchange_rate_liquidate(nonce), for simulateTransaction only."""
    keys = list(dict.fromkeys([payer, oracle, *sources, program]))
    idx = {k: i for i, k in enumerate(keys)}
    data = IX_RATE_LIQUIDATE + struct.pack("<H", nonce)
    accs = [idx[oracle]] + [idx[s] for s in sources]
    ix = bytes([idx[program]]) + _cu16(len(accs)) + bytes(accs) + _cu16(len(data)) + data
    msg = (bytes([1, 0, len(keys) - 1]) + _cu16(len(keys)) + b"".join(b58decode(k) for k in keys)
           + b"\0" * 32 + _cu16(1) + ix)
    return base64.b64encode(_cu16(1) + b"\0" * 64 + msg).decode()


def oracle_rate(rpc: Rpc, oracle: str, nonce: int, sources: list[str],
                program: str = ORACLE_PROGRAM) -> tuple[int | None, str | None]:
    r = rpc.call("simulateTransaction", [oracle_view_tx(oracle, nonce, sources, program=program),
                                         {"encoding": "base64", "sigVerify": False, "replaceRecentBlockhash": True,
                                          "commitment": "confirmed"}])["value"]
    if r.get("err"):
        err = r["err"]
        code = err.get("InstructionError", [None, {}])[1] if isinstance(err, dict) else err
        return None, f"oracle error {code.get('Custom') if isinstance(code, dict) else code}"
    rd = r.get("returnData")
    if not rd:
        return None, "no return data"
    return int.from_bytes(base64.b64decode(rd["data"][0]), "little"), None


# ---------------------------------------------------------------- Jupiter public APIs (USD values, symbols, fallback)
def _get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "loan-health/0.1", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def usd_prices(mints: list[str]) -> dict[str, float]:
    out = {}
    for i in range(0, len(mints), 50):
        try:
            j = _get_json(PRICE_API + ",".join(mints[i:i + 50]))
        except Exception as ex:  # noqa: BLE001 - USD values are informative, keep going
            log.warning("price API: %s", str(ex)[:120])
            continue
        for m, v in (j or {}).items():
            if v and v.get("usdPrice"):
                out[m] = float(v["usdPrice"])
    return out


def token_symbols(mints: list[str]) -> dict[str, str]:
    out = {}
    for i in range(0, len(mints), 50):
        try:
            for t in _get_json(TOKEN_API + ",".join(mints[i:i + 50])) or []:
                out[t["id"]] = t.get("symbol") or t["id"][:4]
        except Exception as ex:  # noqa: BLE001
            log.warning("token API: %s", str(ex)[:120])
    return out


# ---------------------------------------------------------------- loading
class JupiterLend:
    def __init__(self, rpc: Rpc):
        self.rpc = rpc
        self.slot = None
        self.vaults: dict[tuple, dict] = {}        # (market, vault_id) -> config + state + metadata
        self.ticks: dict[tuple, tuple] = {}         # (market, vault, tick) -> (is_liquidated, total_ids, raw_debt)
        self.positions: list[dict] = []
        self.usd: dict[str, float] = {}
        self.symbols: dict[str, str] = {}

    def _gpa(self, program: str, disc: bytes, data_slice: dict | None = None, extra: list | None = None):
        return self.rpc.get_program_accounts(
            program, [{"memcmp": {"offset": 0, "bytes": b58encode(disc)}}, *(extra or [])], data_slice)

    def load(self) -> None:
        self.slot = self.rpc.call("getSlot", [{"commitment": "confirmed"}])
        for mkt, prog in MARKETS:
            for _, d in self._gpa(prog, D_VAULT_CONFIG):
                c = parse_config(d)
                self.vaults[(mkt, c["vault_id"])] = {**c, "market": mkt}
            for parser, disc in ((parse_state, D_VAULT_STATE), (parse_meta, D_VAULT_META)):
                for _, d in self._gpa(prog, disc):
                    x = parser(d)
                    if (mkt, x["vault_id"]) in self.vaults:
                        self.vaults[(mkt, x["vault_id"])].update(x)
            for _, d in self._gpa(prog, D_TICK, {"offset": 0, "length": 27}):
                vid, tick, liq, ids, raw = parse_tick(d)
                self.ticks[(mkt, vid, tick)] = (liq, ids, raw)
            # borrow positions only (is_supply_only_position == 0 at byte 46)
            for a, d in self._gpa(prog, D_POSITION, {"offset": 0, "length": 71},
                                  [{"memcmp": {"offset": 46, "bytes": "1"}}]):
                self.positions.append({**parse_position(a, d), "market": mkt})
        log.info("jupiter lend: %d vaults, %d ticks, %d borrow positions", len(self.vaults), len(self.ticks),
                 len(self.positions))

        mints = sorted({v[k] for v in self.vaults.values() for k in ("supply_token", "borrow_token")})
        self.usd = usd_prices(mints)
        self.symbols = token_symbols(mints)
        self._load_oracle_rates()

    def _load_oracle_rates(self) -> None:
        oracles = sorted({v["oracle"] for v in self.vaults.values() if v.get("total_borrow_raw")})
        programs = {v["oracle"]: v["oracle_program"] for v in self.vaults.values()}
        raw = self.rpc.get_multiple(oracles)
        rates = {}
        for o in oracles:
            if o not in raw:
                rates[o] = (None, "oracle account missing")
                continue
            nonce, srcs = parse_oracle(raw[o])
            try:
                rates[o] = oracle_rate(self.rpc, o, nonce, srcs, program=programs[o])
            except Exception as ex:  # noqa: BLE001
                rates[o] = (None, str(ex)[:80])
        for v in self.vaults.values():
            rate, err = rates.get(v["oracle"], (None, "vault has no debt"))
            v["oracle_rate"], v["oracle_error"] = rate, err
            v["rate_source"] = "oracle" if rate else None
            if not rate:   # fallback: USD prices from Jupiter's price API (both sides are scaled to 9 decimals)
                pc, pd = self.usd.get(v["supply_token"]), self.usd.get(v["borrow_token"])
                if pc and pd:
                    v["oracle_rate"] = int(pc / pd * RATE_PRECISION)
                    v["rate_source"] = "price API (oracle needs a fresh posted price)"

    # ------------------------------------------------------------ per-loan health
    def loans(self) -> list[dict]:
        out = []
        for p in self.positions:
            v = self.vaults.get((p["market"], p["vault_id"]))
            if not v or not v.get("oracle_rate") or not v.get("borrow_ex") or p["tick"] <= MIN_TICK:
                continue
            tk = self.ticks.get((p["market"], p["vault_id"], p["tick"]))
            affected = bool(tk and (tk[0] or tk[1] > p["tick_id"]))
            ratio = ratio_at_tick(p["tick"])
            debt_raw = max(0.0, ratio * (p["supply_raw"] + 1) + 1 - p["dust_raw"])
            if debt_raw <= 0:
                continue
            debt_per_col = v["oracle_rate"] * v["supply_ex"] / v["borrow_ex"]
            threshold = debt_per_col / RATE_PRECISION * v["liquidation_threshold"] / 1000
            max_limit = debt_per_col / RATE_PRECISION * v["liquidation_max_limit"] / 1000
            health = ratio / threshold
            ctok, dtok = v["supply_token"], v["borrow_token"]
            coll_amt = p["supply_raw"] * v["supply_ex"] / EX_PRECISION / 10 ** RAW_DECIMALS
            debt_amt = debt_raw * v["borrow_ex"] / EX_PRECISION / 10 ** RAW_DECIMALS
            out.append({
                "position": p["addr"], "market": p["market"], "vault_id": p["vault_id"], "nft_id": p["nft_id"], "tick": p["tick"],
                "health": health, "distance": 1 - health, "beyond_max_limit": ratio > max_limit,
                "affected_by_liquidation": affected,
                "coll_symbol": self.symbols.get(ctok, ctok[:4]), "debt_symbol": self.symbols.get(dtok, dtok[:4]),
                "coll": coll_amt * self.usd.get(ctok, 0.0), "debt": debt_amt * self.usd.get(dtok, 0.0),
                "rate_source": v["rate_source"],
            })
        return out


# ---------------------------------------------------------------- snapshot
def build(jl: JupiterLend, min_debt: float = 10.0, big_loan: float = 1000.0, top_n: int = 25) -> dict:
    every = jl.loans()
    clean = [ln for ln in every if not ln["affected_by_liquidation"]]
    loans = [ln for ln in clean if ln["debt"] >= min_debt]
    affected = [ln for ln in every if ln["affected_by_liquidation"]]

    bands = {b[0]: {"loans": 0, "debt_usd": 0.0, "collateral_usd": 0.0} for b in BANDS}
    for ln in loans:
        b = bands[band_of(ln["distance"])]
        b["loans"] += 1
        b["debt_usd"] += ln["debt"]
        b["collateral_usd"] += ln["coll"]
    band_rows = [{"label": lab, "min_distance": lo, "max_distance": hi, "loans": bands[lab]["loans"],
                  "debt_usd": r2(bands[lab]["debt_usd"]), "collateral_usd": r2(bands[lab]["collateral_usd"])}
                 for lab, lo, hi in BANDS]
    within = []
    for w in WITHIN:
        sel = [ln for ln in loans if 0 < ln["distance"] <= w]
        within.append({"within_pct": round(w * 100), "loans": len(sel), "debt_usd": r2(sum(x["debt"] for x in sel)),
                       "correlated_debt_usd": r2(sum(x["debt"] for x in sel
                                                     if correlated(x["coll_symbol"], x["debt_symbol"]))),
                       "collateral_usd": r2(sum(x["coll"] for x in sel))})
    liq_now = [ln for ln in loans if ln["distance"] <= 0]

    pairs = collections.defaultdict(lambda: {"loans": 0, "debt_usd": 0.0, "liquidatable_usd": 0.0,
                                             "within_2pct_usd": 0.0, "within_5pct_usd": 0.0, "within_10pct_usd": 0.0})
    for ln in loans:
        p = pairs[(ln["coll_symbol"], ln["debt_symbol"])]
        p["loans"] += 1
        p["debt_usd"] += ln["debt"]
        if ln["distance"] <= 0:
            p["liquidatable_usd"] += ln["debt"]
        else:
            for w, k in ((0.02, "within_2pct_usd"), (0.05, "within_5pct_usd"), (0.10, "within_10pct_usd")):
                if ln["distance"] <= w:
                    p[k] += ln["debt"]
    pair_rows = sorted(({"collateral": c, "debt": d, "correlated": correlated(c, d),
                         **{k: (r2(v) if isinstance(v, float) else v) for k, v in p.items()}}
                        for (c, d), p in pairs.items()),
                       key=lambda x: (-x["within_10pct_usd"] - x["liquidatable_usd"], -x["debt_usd"]))

    risky = sorted((ln for ln in loans if ln["debt"] >= big_loan and ln["distance"] <= 0.10),
                   key=lambda ln: ln["distance"])
    top = [{"position": ln["position"], "market": ln["market"], "vault_id": ln["vault_id"], "nft_id": ln["nft_id"],
            "health": round(ln["health"], 5), "distance_pct": round(ln["distance"] * 100, 3),
            "debt_usd": r2(ln["debt"]), "collateral_usd": r2(ln["coll"]), "collateral": ln["coll_symbol"],
            "debt": ln["debt_symbol"], "correlated": correlated(ln["coll_symbol"], ln["debt_symbol"]),
            "price": ln["rate_source"]} for ln in risky[:top_n]]

    # stress: a family falls X% in USD; health scales with debt_price / collateral_price
    base_liq = {ln["position"] for ln in liq_now}
    scenarios = []
    for name, fams in SCENARIOS:
        rows = []
        for s in SHOCKS:
            m = lambda sym: (1 - s / 100) if family(sym) in fams else 1.0  # noqa: E731
            n = d = nn = nd = 0.0
            for ln in loans:
                mc, md = m(ln["coll_symbol"]), m(ln["debt_symbol"])
                if ln["health"] * md / mc >= 1.0:
                    sd = ln["debt"] * md
                    n += 1
                    d += sd
                    if ln["position"] not in base_liq:
                        nn += 1
                        nd += sd
            rows.append({"drop_pct": s, "loans": int(n), "debt_usd": r2(d), "new_loans": int(nn),
                         "new_debt_usd": r2(nd)})
        scenarios.append({"name": name, "families": list(fams), "rows": rows})

    vault_rows = []
    for (mkt, vid), v in sorted(jl.vaults.items()):
        if not v.get("total_borrow_raw"):
            continue
        dtok, ctok = v["borrow_token"], v["supply_token"]
        tb = v["total_borrow_raw"] * v["borrow_ex"] / EX_PRECISION / 10 ** RAW_DECIMALS * jl.usd.get(dtok, 0.0)
        ts = v["total_supply_raw"] * v["supply_ex"] / EX_PRECISION / 10 ** RAW_DECIMALS * jl.usd.get(ctok, 0.0)
        mine = [ln for ln in every if ln["vault_id"] == vid and ln["market"] == mkt]
        vault_rows.append({
            "market": mkt, "vault_id": vid, "collateral": jl.symbols.get(ctok, ctok[:4]), "debt": jl.symbols.get(dtok, dtok[:4]),
            "vault_type": v["vault_type"], "liquidation_threshold": v["liquidation_threshold"] / 1000,
            "liquidation_max_limit": v["liquidation_max_limit"] / 1000,
            "total_borrow_usd": r2(tb), "total_supply_usd": r2(ts),
            "positions_debt_usd": r2(sum(x["debt"] for x in mine)),
            "price_source": v.get("rate_source"), "oracle_error": v.get("oracle_error"),
        })

    total_borrow = sum(x["total_borrow_usd"] for x in vault_rows)
    covered = sum(x["debt"] for x in every)
    now = time.time()
    return {
        "schema": SCHEMA,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "ts": round(now), "slot": jl.slot,
        "protocol": {"name": "Jupiter Lend (Borrow vaults)",
                     "markets": [{"label": m, "vaults_program": p} for m, p in MARKETS]},
        "status": "prototype",
        "price_source": "per-vault oracle price from a simulated call of the oracle program's own view instruction "
                        "(get_exchange_rate_liquidate); fallback: Jupiter price API where the oracle needs a fresh "
                        "posted Pyth price. USD values from Jupiter's price API.",
        "params": {"min_debt_usd": min_debt, "big_loan_usd": big_loan,
                   "distance": "1 - health; health = 1.0015^tick / (oracle debt-per-collateral x liquidation threshold)"},
        "totals": {
            "loans": len(loans), "debt_usd": r2(sum(x["debt"] for x in loans)),
            "collateral_usd": r2(sum(x["coll"] for x in loans)),
            "liquidatable_now": {"loans": len(liq_now), "debt_usd": r2(sum(x["debt"] for x in liq_now))},
            "affected_by_liquidation": {"loans": len(affected), "debt_usd_before": r2(sum(x["debt"] for x in affected)),
                                        "note": "positions in ticks that were liquidated; shown separately until the "
                                                "branch history is replayed"},
            "vaults_total_borrow_usd": r2(total_borrow),
            "coverage_pct": round(covered / total_borrow * 100, 2) if total_borrow else None,
        },
        "bands": band_rows, "within": within, "by_pair": [p for p in pair_rows if p["debt_usd"] >= 1][:25],
        "top_loans": top,
        "stress": {"shocks_pct": list(SHOCKS), "note": "the named assets fall in USD, everything else unchanged",
                   "scenarios": scenarios},
        "vaults": vault_rows,
        "families": list(FAMILIES),
    }
