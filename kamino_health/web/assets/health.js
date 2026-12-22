/* Kamino Loan Health - the health math of kamino_health/health.py and the account decoding of layout.py, in JS.
 *
 * Used by live mode in the browser (window.KH) and by tests/test_health_js.mjs under node (module.exports), which
 * runs it on the same captured account bytes as the Python tests and fails CI if the two drift apart (> 1e-6).
 * Keep every formula and every operation order identical to the Python; the comments name the Python source.
 * No dependencies. Large integers are read as BigInt and converted to Number exactly where Python converts to float.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.KH = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  var SF = Math.pow(2, 60);                 // layout.SF: fixed point with 60 fractional bits
  var B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
  // layout.py offsets
  var O_BASE = 16;
  var O_DEP = 96, O_DEP_STRIDE = 136, O_DEP_N = 8;
  var O_BOR = 1208, O_BOR_STRIDE = 200, O_BOR_N = 5;
  var O_EG = 2285;
  var R_STATE_BASE = 224;
  var SCOPE_BASE = 40, SCOPE_STRIDE = 56;

  function pow10(n) { return Number("1e" + n); }   // exact for the integer powers Python's 10 ** n gives as floats

  // ---------------------------------------------------------------- bytes
  function b64decode(s) {
    if (typeof atob === "function") {
      var bin = atob(s), out = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
      return out;
    }
    return new Uint8Array(Buffer.from(s, "base64"));  // node
  }

  // little-endian unsigned integer of n bytes at offset o, as BigInt (0n past the end, like Python slicing)
  function uint(d, o, n) {
    var v = 0n;
    for (var i = n - 1; i >= 0; i--) v = (v << 8n) | BigInt(o + i < d.length && o + i >= 0 ? d[o + i] : 0);
    return v;
  }
  function u64(d, o) { return uint(d, o, 8); }
  function u128(d, o) { return uint(d, o, 16); }
  function isZero(d, o, n) {
    for (var i = 0; i < n; i++) if (d[o + i]) return false;
    return true;
  }

  function b58encode(b) {
    var n = 0n;
    for (var i = 0; i < b.length; i++) n = (n << 8n) | BigInt(b[i]);
    var out = "";
    while (n > 0n) { out = B58[Number(n % 58n)] + out; n /= 58n; }
    for (var j = 0; j < b.length && b[j] === 0; j++) out = "1" + out;
    return out;
  }

  // ---------------------------------------------------------------- layout.py decoders
  /* layout.Obligation. `d` holds the account bytes starting at absolute offset `base` (16 for the dataSlice the
   * snapshot and live mode fetch, 0 for a whole account). */
  function decodeObligation(d, base) {
    base = base == null ? O_BASE : base;
    var ob = { slot: Number(u64(d, 16 - base)), eg: d[O_EG - base], deps: [], bors: [] };
    for (var i = 0; i < O_DEP_N; i++) {
      var o = O_DEP - base + i * O_DEP_STRIDE;
      if (!isZero(d, o, 32)) {
        var amt = u64(d, o + 32);
        if (amt) ob.deps.push([b58encode(d.subarray(o, o + 32)), amt]);
      }
    }
    for (var k = 0; k < O_BOR_N; k++) {
      var p = O_BOR - base + k * O_BOR_STRIDE;
      if (!isZero(d, p, 32)) {
        var a = Number(u128(d, p + 88)) / SF;
        if (a) ob.bors.push([b58encode(d.subarray(p, p + 32)), a, uint(d, p + 32, 32)]);
      }
    }
    return ob;
  }

  /* The fields of layout.Reserve that change between snapshots. `d` starts at absolute offset `base`
   * (224 = R_STATE_BASE for live mode's dataSlice, 0 for a whole account). */
  function decodeReserveState(d, base) {
    base = base == null ? R_STATE_BASE : base;
    var at = function (abs) { return abs - base; };
    var decimals = Number(u64(d, at(272)));
    var borrowed = Number(u128(d, at(232)) - u128(d, at(344)) - u128(d, at(360)) - u128(d, at(376))) / SF;
    var totalLiquidity = Number(u64(d, at(224))) + borrowed;
    var cSupply = Number(u64(d, at(2592)));
    return {
      decimals: decimals,
      scale: pow10(decimals),
      stored_price: Number(u128(d, at(248))) / SF,
      stored_price_ts: Number(u64(d, at(264))),
      cum_borrow_rate: uint(d, at(296), 32),
      liq_per_ctoken: cSupply ? totalLiquidity / cSupply : 1.0
    };
  }

  /* Static config of layout.Reserve (whole account) in the shape the snapshot publishes under live.reserves,
   * except that scope_feed is the feed address here (the snapshot gives an index into live.scope_feeds). */
  function decodeReserveConfig(d) {
    var end = 5064;                                   // .rstrip(b"\0").decode(errors="replace")
    while (end > 5032 && !d[end - 1]) end--;
    var sym = new TextDecoder("utf-8").decode(d.subarray(5032, end));
    var chain = [];
    for (var k = 0; k < 4; k++) {
      var x = d[5144 + 2 * k] | (d[5145 + 2 * k] << 8);
      if (x !== 65535) chain.push(x);
    }
    var noFeed = isZero(d, 5112, 32);
    return {
      symbol: sym,
      liquidation_threshold: d[4873] / 100,
      borrow_factor: Number(u64(d, 5008)) / 100 || 1.0,
      scope_feed: b58encode(d.subarray(5112, 5144)),
      scope_chain: noFeed ? [] : chain
    };
  }

  /* layout.Market elevation groups -> {id: liquidation threshold} */
  function decodeElevationGroups(d) {
    var out = {};
    for (var i = 0; i < 32; i++) {
      var o = 200 + i * 72, gid = d[o + 2];
      if (gid) out[gid] = d[o + 4] / 100;
    }
    return out;
  }

  /* layout.scope_entry -> [price or null, slot, unix ts] */
  function scopeEntry(d, i) {
    var o = SCOPE_BASE + SCOPE_STRIDE * i;
    if (!d || d.length < o + 32) return [null, 0, 0];
    var val = u64(d, o), exp = Number(u64(d, o + 8));
    var price = val && exp <= 30 ? Number(val) / pow10(exp) : null;
    return [price, Number(u64(d, o + 16)), Number(u64(d, o + 24))];
  }

  // ---------------------------------------------------------------- health.py
  /* MarketState.load_prices for one reserve. cfg: {scope_chain}, state: decodeReserveState(...),
   * feed: bytes of the reserve's Scope account (or null), now: unix seconds. -> {price, source, age} */
  function priceReserve(cfg, state, feed, now) {
    var p = null, tsMin = null;
    var chain = cfg.scope_chain || [];
    if (feed && chain.length) {
      p = 1.0;
      for (var i = 0; i < chain.length; i++) {
        var e = scopeEntry(feed, chain[i]);
        if (!e[0]) { p = null; break; }
        p *= e[0];
        tsMin = tsMin === null ? e[2] : Math.min(tsMin, e[2]);
      }
    }
    if (p) return { price: p, source: "scope", age: tsMin ? Math.max(0, now - tsMin) : null };
    return { price: state ? state.stored_price : null, source: "reserve",
             age: state && state.stored_price_ts ? Math.max(0, now - state.stored_price_ts) : null };
  }

  /* MarketState.loan with price_mode "oracle".
   * ob: decodeObligation(...); reserves: {address: {cfg: {symbol, liquidation_threshold, borrow_factor},
   * state: decodeReserveState(...), price: Number}}; egs: {id: liquidation threshold}.
   * -> null (no debt) or {health, distance, debt, coll, adj_debt, unhealthy, coll_assets, debt_assets, eg} */
  function loanHealth(ob, reserves, egs) {
    var egThr = ob.eg && egs && Object.prototype.hasOwnProperty.call(egs, ob.eg) ? egs[ob.eg] : null;
    var eg = egThr !== null;
    var coll = 0.0, unh = 0.0, debt = 0.0, adj = 0.0, cvals = [], dvals = [];
    var i, r, v;
    for (i = 0; i < ob.deps.length; i++) {
      r = reserves[ob.deps[i][0]];
      if (!r || !r.state) continue;
      v = Number(ob.deps[i][1]) * r.state.liq_per_ctoken / r.state.scale * r.price;
      var w = v * (eg ? egThr : r.cfg.liquidation_threshold);   // elevation group overrides the reserve threshold
      coll += v;
      unh += w;
      cvals.push([v, r.cfg.symbol]);
    }
    for (i = 0; i < ob.bors.length; i++) {
      var b = ob.bors[i];
      r = reserves[b[0]];
      if (!r || !r.state) continue;
      // accrue interest since the loan's last refresh using the reserve's cumulative borrow rate
      var ratio = b[2] ? Number(r.state.cum_borrow_rate) / Number(b[2]) : 1.0;
      v = b[1] * ratio / r.state.scale * r.price;
      var a = v * (eg ? 1.0 : r.cfg.borrow_factor);              // borrow factor is 1 inside elevation groups
      debt += v;
      adj += a;
      dvals.push([v, r.cfg.symbol]);
    }
    if (!dvals.length) return null;
    var health = unh > 0 ? adj / unh : Infinity;
    // Python sorts (value, symbol) tuples in reverse
    var desc = function (x, y) { return y[0] - x[0] || (y[1] < x[1] ? -1 : y[1] > x[1] ? 1 : 0); };
    cvals.sort(desc);
    dvals.sort(desc);
    return {
      health: health, distance: 1.0 - health, debt: debt, coll: coll, adj_debt: adj, unhealthy: unh,
      coll_assets: cvals.map(function (x) { return x[1]; }), debt_assets: dvals.map(function (x) { return x[1]; }),
      eg: ob.eg
    };
  }

  return {
    SF: SF, b64decode: b64decode, b58encode: b58encode, u64: u64, u128: u128,
    decodeObligation: decodeObligation, decodeReserveState: decodeReserveState,
    decodeReserveConfig: decodeReserveConfig, decodeElevationGroups: decodeElevationGroups,
    scopeEntry: scopeEntry, priceReserve: priceReserve, loanHealth: loanHealth
  };
});
