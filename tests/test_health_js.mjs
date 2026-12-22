// Parity test: web/assets/health.js (live mode) vs the Python health math, on the same real account bytes.
// Run: node --test tests/   (no npm dependencies). Fails if any result differs from Python by more than 1e-6.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const KH = createRequire(import.meta.url)(join(here, "..", "kamino_health", "web", "assets", "health.js"));
const fx = JSON.parse(readFileSync(join(here, "fixtures", "live_parity.json"), "utf8"));
const TOL = 1e-6;
const bytes = (s) => KH.b64decode(s);
const relDiff = (a, b) => (a === b ? 0 : Math.abs(a - b) / Math.max(1, Math.abs(b)));

// Build what live mode builds: the reserve state from the same dataSlice the browser requests, the static config
// from the snapshot's live section, prices from the Scope accounts.
const live = fx.live;
const rs = live.reserve_slice;
const feeds = live.scope_feeds.map((a) => bytes(fx.scope[a]));
const reserves = {};
for (const [addr, b64] of Object.entries(fx.reserves)) {
  const full = bytes(b64);
  const cfg = live.reserves[addr];
  const state = KH.decodeReserveState(full.subarray(rs.offset, rs.offset + rs.length), rs.offset);
  const feed = cfg.scope_feed == null ? null : feeds[cfg.scope_feed];
  const p = KH.priceReserve(cfg, state, feed, fx.now);
  reserves[addr] = { cfg, state, price: p.price, src: p.source, age: p.age };
}

test("reserve config decoded from bytes equals the config the snapshot publishes", () => {
  for (const [addr, b64] of Object.entries(fx.reserves)) {
    const c = KH.decodeReserveConfig(bytes(b64));
    const pub = live.reserves[addr];
    assert.equal(c.symbol, pub.symbol, addr);
    assert.equal(c.liquidation_threshold, pub.liquidation_threshold, addr);
    assert.equal(c.borrow_factor, pub.borrow_factor, addr);
    assert.deepEqual(c.scope_chain, pub.scope_chain, addr);
    if (pub.scope_feed != null) assert.equal(c.scope_feed, live.scope_feeds[pub.scope_feed], addr);
  }
  const egs = KH.decodeElevationGroups(bytes(fx.market.data));
  assert.deepEqual(Object.fromEntries(Object.entries(egs).map(([k, v]) => [String(k), v])), live.elevation_groups);
});

test("whole-account and sliced reserve decoding agree", () => {
  for (const b64 of Object.values(fx.reserves)) {
    const full = bytes(b64);
    const a = KH.decodeReserveState(full, 0);
    const b = KH.decodeReserveState(full.subarray(rs.offset, rs.offset + rs.length), rs.offset);
    assert.deepEqual(a, b);
  }
});

test("prices match Python (Scope chains, fallback, oracle age)", () => {
  let max = 0;
  for (const [addr, e] of Object.entries(fx.expected.prices)) {
    const r = reserves[addr];
    assert.equal(r.src, e.source, addr);
    const d = relDiff(r.price, e.price);
    max = Math.max(max, d);
    assert.ok(d <= TOL, `${addr} price ${r.price} vs ${e.price}`);
    if (e.age == null) assert.equal(r.age, null);
    else assert.ok(Math.abs(r.age - e.age) <= TOL, `${addr} age ${r.age} vs ${e.age}`);
  }
  console.log(`# prices: ${Object.keys(fx.expected.prices).length} reserves, max relative diff ${max.toExponential(2)}`);
});

test("loan health matches Python within 1e-6", () => {
  const egs = live.elevation_groups;
  let maxHealth = 0, maxAny = 0, n = 0;
  for (const [key, e] of Object.entries(fx.expected.loans)) {
    const ob = KH.decodeObligation(bytes(fx.obligations[key]), fx.obligation_slice.offset);
    const ln = KH.loanHealth(ob, reserves, egs);
    if (e === null) { assert.equal(ln, null, key); continue; }
    assert.ok(ln, key);
    n++;
    if (e.health === "inf") assert.equal(ln.health, Infinity, key);
    else {
      const d = Math.abs(ln.health - e.health);
      maxHealth = Math.max(maxHealth, d);
      assert.ok(d <= TOL, `${key} health ${ln.health} vs ${e.health}`);
    }
    for (const f of ["debt", "coll", "adj_debt", "unhealthy"]) {
      const d = relDiff(ln[f], e[f]);
      maxAny = Math.max(maxAny, d);
      assert.ok(d <= TOL, `${key} ${f} ${ln[f]} vs ${e[f]}`);
    }
    assert.deepEqual(ln.coll_assets, e.coll_assets, key);
    assert.deepEqual(ln.debt_assets, e.debt_assets, key);
    assert.equal(ln.eg, e.eg, key);
  }
  console.log(`# loans: ${n} with debt, max |health diff| ${maxHealth.toExponential(2)}, ` +
              `max relative USD diff ${maxAny.toExponential(2)}`);
});

test("base58 and integer helpers", () => {
  assert.equal(KH.b58encode(new Uint8Array([1])), "2");
  assert.equal(KH.b58encode(new Uint8Array(32)), "1".repeat(32));
  const d = new Uint8Array(16).fill(255);
  assert.equal(KH.u128(d, 0), (1n << 128n) - 1n);
  assert.equal(KH.u64(d, 12), (1n << 32n) - 1n, "reads past the end as zero bytes, like Python slicing");
  assert.deepEqual(KH.scopeEntry(new Uint8Array(10), 0), [null, 0, 0]);
});
