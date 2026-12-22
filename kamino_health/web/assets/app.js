/* Kamino Loan Health - progressive enhancement only. The page is complete without this file. */
(function () {
  "use strict";
  var $ = function (s, r) { return (r || document).querySelector(s); };
  var $$ = function (s, r) { return Array.prototype.slice.call((r || document).querySelectorAll(s)); };
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }

  /* ---------- freshness: "Updated 4 min ago" + live / delayed / stale state */
  var fresh = $("#fresh");
  var liveOn = false;   // set once live mode has data: it then owns the pill
  var snapTs = fresh ? parseInt(fresh.getAttribute("data-ts"), 10) : NaN;
  function ago(sec) {
    if (sec < 45) return "just now";
    var m = Math.round(sec / 60);
    if (m < 60) return m + " min ago";
    var h = Math.floor(m / 60);
    if (h < 48) return h + " h " + (m % 60 ? (m % 60) + " min " : "") + "ago";
    return Math.round(h / 24) + " days ago";
  }
  function tickFresh() {
    if (!fresh || !snapTs || liveOn) return;
    var age = Math.max(0, Date.now() / 1000 - snapTs);
    var state = age <= 30 * 60 ? "live" : age <= 90 * 60 ? "delayed" : "stale";
    var label = state === "live" ? "Live" : state === "delayed" ? "Delayed" : "Stale";
    fresh.setAttribute("data-state", state);
    var t = $(".fresh-t", fresh);
    t.textContent = "";
    t.appendChild(el("b", null, label));
    t.appendChild(document.createTextNode(" · "));
    t.appendChild(el("span", "fr-u", "updated "));
    t.appendChild(document.createTextNode(ago(age)));
    fresh.title = "Snapshot taken " + new Date(snapTs * 1000).toLocaleString() + " (rebuilt about every 15 minutes)";
  }
  tickFresh();
  setInterval(tickFresh, 30000);

  /* ---------- newer snapshot available? (polls the public JSON) */
  var poll = parseInt(document.body.getAttribute("data-poll"), 10);
  if (poll && snapTs && window.fetch) {
    var check = function () {
      if (document.hidden) return;
      fetch("data/latest.json?t=" + Date.now(), { cache: "no-store" })
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (j) { if (j && j.ts && j.ts > snapTs) $("#notice").hidden = false; })
        .catch(function () {});
    };
    setInterval(check, Math.max(120, Math.min(poll, 600)) * 1000);
    document.addEventListener("visibilitychange", function () { if (!document.hidden) check(); });
    var rl = $("#reload");
    if (rl) rl.addEventListener("click", function () { location.reload(); });
  }

  /* ---------- theme toggle (follows the OS until the reader picks one) */
  var tbtn = $("#theme");
  var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  function effective() {
    var t = document.documentElement.dataset.theme;
    return t || (mq && mq.matches ? "dark" : "light");
  }
  function syncThemeBtn() {
    var next = effective() === "dark" ? "light" : "dark";
    tbtn.setAttribute("aria-label", "Switch to " + next + " theme");
    tbtn.title = "Switch to " + next + " theme";
  }
  if (tbtn) {
    tbtn.hidden = false;
    syncThemeBtn();
    tbtn.addEventListener("click", function () {
      var next = effective() === "dark" ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem("kh-theme", next); } catch (e) {}
      syncThemeBtn();
    });
    if (mq && mq.addEventListener) mq.addEventListener("change", syncThemeBtn);
  }

  /* ---------- tooltip */
  var tt = $("#tt");
  function showTip(title, rows, x, y) {
    tt.textContent = "";
    if (title) tt.appendChild(el("div", "tt-t", title));
    rows.forEach(function (r) {
      var row = el("div", "tt-r");
      var lab = el("span");
      if (r[2]) { var k = el("i", "tt-k"); k.style.background = r[2]; lab.appendChild(k); }
      lab.appendChild(document.createTextNode(r[0]));
      row.appendChild(lab);
      row.appendChild(el("b", null, r[1]));
      tt.appendChild(row);
    });
    tt.hidden = false;
    var w = tt.offsetWidth, h = tt.offsetHeight, vw = window.innerWidth, vh = window.innerHeight;
    var left = x + 16, top = y + 16;
    if (left + w > vw - 8) left = Math.max(8, x - w - 16);
    if (top + h > vh - 8) top = Math.max(8, y - h - 16);
    tt.style.left = left + "px";
    tt.style.top = top + "px";
  }
  function hideTip() { tt.hidden = true; }

  $$("[data-tt]").forEach(function (n) {
    var d;
    try { d = JSON.parse(n.getAttribute("data-tt")); } catch (e) { return; }
    n.addEventListener("pointermove", function (ev) { showTip(d.t, d.r, ev.clientX, ev.clientY); });
    n.addEventListener("pointerleave", hideTip);
    n.addEventListener("focus", function () {
      var b = n.getBoundingClientRect();
      showTip(d.t, d.r, b.left + Math.min(b.width * 0.5, 260), b.bottom - 8);
    });
    n.addEventListener("blur", hideTip);
  });
  window.addEventListener("scroll", hideTip, { passive: true });

  /* ---------- stress line chart: crosshair snapping to the nearest shock, one tooltip with every series */
  $$(".lc[data-chart]").forEach(function (fig) {
    var d;
    try { d = JSON.parse(fig.getAttribute("data-chart")); } catch (e) { return; }
    var plot = $(".lc-plot", fig);
    var hair = el("div", "hair");
    hair.hidden = true;
    plot.appendChild(hair);
    var dots = d.series.map(function (s) {
      var dot = el("div", "hdot");
      dot.style.background = s.c;
      dot.hidden = true;
      plot.appendChild(dot);
      return dot;
    });
    var idx = -1;
    function show(i, cx, cy) {
      idx = i;
      var x = d.xs[i] / d.xmax * 100;
      hair.style.left = x + "%";
      hair.hidden = false;
      d.series.forEach(function (s, k) {
        var y = s.y[i];
        if (y == null) { dots[k].hidden = true; return; }
        dots[k].style.left = x + "%";
        dots[k].style.top = (100 - y / d.ymax * 100) + "%";
        dots[k].hidden = false;
      });
      var rows = d.series.map(function (s) { return [s.n, s.f[i], s.c]; });
      var title = d.xs[i] === 0 ? "Today (no price change)" : "Prices fall " + d.xs[i] + "%";
      if (cx == null) {
        var b = plot.getBoundingClientRect();
        cx = b.left + b.width * x / 100;
        cy = b.top + 10;
      }
      showTip(title, rows, cx, cy);
    }
    function hide() {
      hair.hidden = true;
      dots.forEach(function (dd) { dd.hidden = true; });
      hideTip();
    }
    function nearest(clientX) {
      var b = plot.getBoundingClientRect();
      var xv = (clientX - b.left) / b.width * d.xmax, best = 0;
      d.xs.forEach(function (x, i) { if (Math.abs(x - xv) < Math.abs(d.xs[best] - xv)) best = i; });
      return best;
    }
    fig.addEventListener("pointermove", function (ev) { show(nearest(ev.clientX), ev.clientX, ev.clientY); });
    fig.addEventListener("pointerleave", hide);
    fig.addEventListener("focus", function () { show(idx < 0 ? d.xs.length - 1 : idx); });
    fig.addEventListener("blur", hide);
    fig.addEventListener("keydown", function (ev) {
      if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") {
        ev.preventDefault();
        var n = Math.max(0, Math.min(d.xs.length - 1, (idx < 0 ? 0 : idx) + (ev.key === "ArrowRight" ? 1 : -1)));
        show(n);
      } else if (ev.key === "Escape") { hide(); }
    });
  });

  /* ---------- sortable tables */
  $$("table.sortable").forEach(function (table) {
    var ths = $$("thead th", table);
    ths.forEach(function (th, col) {
      var b = el("button");
      b.type = "button";
      while (th.firstChild) b.appendChild(th.firstChild);
      th.appendChild(b);
      b.addEventListener("click", function () {
        var cur = th.getAttribute("aria-sort");
        var numeric = th.classList.contains("num");
        var dir = cur === "descending" ? "ascending" : cur === "ascending" ? "descending" : (numeric ? "descending" : "ascending");
        ths.forEach(function (o) { o.removeAttribute("aria-sort"); });
        th.setAttribute("aria-sort", dir);
        sortTable(table);
      });
    });
  });
  // sort by the column marked aria-sort (also re-run by live mode after values change)
  // (col, dir: an explicit order used when the reader has not picked one)
  function sortTable(table, defCol, defDir) {
    var ths = $$("thead th", table), col = -1;
    ths.forEach(function (th, i) { if (th.hasAttribute("aria-sort")) col = i; });
    var dir = col >= 0 ? ths[col].getAttribute("aria-sort") : defDir;
    if (col < 0) col = defCol == null ? -1 : defCol;
    if (col < 0) return;
    var numeric = ths[col].classList.contains("num");
    var tb = table.tBodies[0];
    var rows = Array.prototype.slice.call(tb.rows);
    rows.sort(function (a, z) {
      var va = a.cells[col].getAttribute("data-v"), vz = z.cells[col].getAttribute("data-v");
      var r;
      if (numeric) r = (parseFloat(va) || 0) - (parseFloat(vz) || 0);
      else r = String(va).localeCompare(String(vz));
      return dir === "ascending" ? r : -r;
    });
    rows.forEach(function (r) { tb.appendChild(r); });
  }

  /* ---------- positions: tabs + filter */
  var tabs = $$(".tabs [role=tab]");
  if (tabs.length > 1) {
    $(".tabs").hidden = false;
    var select = function (t, focus) {
      tabs.forEach(function (o) {
        var on = o === t;
        o.setAttribute("aria-selected", on ? "true" : "false");
        o.tabIndex = on ? 0 : -1;
        var p = document.getElementById(o.getAttribute("aria-controls"));
        if (on) p.removeAttribute("data-inactive"); else p.setAttribute("data-inactive", "");
      });
      if (focus) t.focus();
      applyFilter();
    };
    tabs.forEach(function (t, i) {
      t.addEventListener("click", function () { select(t); });
      t.addEventListener("keydown", function (ev) {
        if (ev.key === "ArrowRight" || ev.key === "ArrowLeft") {
          ev.preventDefault();
          select(tabs[(i + (ev.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length], true);
        }
      });
    });
  } else {
    $$(".tabpanel").forEach(function (p) { p.removeAttribute("data-inactive"); });
  }
  var q = $("#pos-q"), loops = $("#pos-loops"), cnt = $("#pos-count");
  function applyFilter() {
    if (!q) return;
    var term = q.value.trim().toLowerCase(), hide = loops.checked;
    $$(".tabpanel").forEach(function (p) {
      var rows = $$("tbody tr", p), shown = 0;
      rows.forEach(function (r) {
        var ok = (!term || r.getAttribute("data-s").indexOf(term) >= 0) && !(hide && r.getAttribute("data-loop") === "1");
        r.hidden = !ok;
        if (ok) shown++;
      });
      $(".empty", p).hidden = shown > 0;
      if (!p.hasAttribute("data-inactive")) cnt.textContent = "Showing " + shown + " of " + rows.length;
    });
  }
  if (q) {
    $(".filters").hidden = false;
    q.addEventListener("input", applyFilter);
    loops.addEventListener("change", applyFilter);
    applyFilter();
  }

  /* ---------- live mode
   * Between snapshots, re-read from Solana (getMultipleAccounts only, small byte slices): the Scope price accounts
   * every ~10 s, the tracked obligations (the loans in "Riskiest positions") every ~15 s and the reserves' changing
   * fields (cumulative borrow rate, cToken rate, stored price) every ~60 s; recompute those loans' health with
   * assets/health.js, the JS port of health.py. Market-wide figures stay the snapshot's and are labelled so.
   * Pauses while the tab is hidden, backs off on errors / 429s and falls back to the snapshot with a note. */
  (function () {
    var KH = window.KH, sn = $("#snapshot");
    if (!KH || !sn || !fresh || !window.fetch || typeof BigInt !== "function" || !window.JSON) return;
    var snap;
    try { snap = JSON.parse(sn.textContent); } catch (e) { return; }
    var L = snap && snap.live;
    if (!L || !L.rpc || !L.obligations || !L.obligations.length || !L.reserves || !L.scope_feeds) return;
    var cad = L.cadence_s || {};
    var every = { reserves: (cad.reserves || 60) * 1000, prices: (cad.prices || 10) * 1000,
                  obligations: (cad.obligations || 15) * 1000 };
    var order = ["prices", "obligations", "reserves"];   // reserves last: their keys come from the obligations
    var reduceMq = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
    var host = L.rpc.replace(/^https?:\/\//, "").split("/")[0];
    var resKeys = Object.keys(L.reserves);
    var perCall = Math.max(1, Math.min(100, L.max_accounts_per_request || 10));
    // reserves whose changing fields we re-read: the ones the tracked loans deposit in or borrow from
    function neededReserves() {
      var seen = {};
      Object.keys(S.obs || {}).forEach(function (k) {
        var ob = S.obs[k];
        if (!ob) return;
        ob.deps.concat(ob.bors).forEach(function (x) { if (L.reserves[x[0]]) seen[x[0]] = 1; });
      });
      return Object.keys(seen).sort();
    }
    function missingReserves() {
      return neededReserves().some(function (k) { return !S.states[k]; });
    }
    var S = {                               // exposed as window.KHLive for debugging and the headless checks
      rpc: L.rpc, slot: 0, last: { reserves: 0, prices: 0, obligations: 0 }, slots: {},
      feeds: null, states: {}, obs: null, prices: {}, loans: {}, fails: 0, pausedUntil: 0, error: null,
      requests: 0, updates: 0
    };
    window.KHLive = S;
    var busy = false;

    function rpc(keys, slice) {
      var cfg = { encoding: "base64", commitment: L.commitment || "confirmed" };
      if (slice) cfg.dataSlice = slice;
      var ctl = window.AbortController ? new AbortController() : null;
      var timer = setTimeout(function () { if (ctl) ctl.abort(); }, 15000);
      S.requests++;
      return fetch(L.rpc, {
        method: "POST", headers: { "Content-Type": "application/json" }, cache: "no-store", credentials: "omit",
        referrerPolicy: "no-referrer", signal: ctl ? ctl.signal : undefined,
        body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "getMultipleAccounts", params: [keys, cfg] })
      }).then(function (r) {
        clearTimeout(timer);
        if (r.status === 429) {
          var err = new Error("rate limited");
          err.retry = parseInt(r.headers.get("Retry-After"), 10) || 0;
          throw err;
        }
        if (!r.ok) throw new Error("HTTP " + r.status);
        return r.json();
      }).then(function (j) {
        if (j.error || !j.result) throw new Error("RPC error " + ((j.error && j.error.code) || ""));
        var slot = j.result.context && j.result.context.slot;
        if (slot > S.slot) S.slot = slot;
        return { slot: slot, values: j.result.value.map(function (a) { return a ? KH.b64decode(a.data[0]) : null; }) };
      }, function (e) { clearTimeout(timer); throw e; });
    }
    function rpcAll(keys, slice) {           // the RPC caps accounts per call; one call at a time
      var parts = [];
      for (var i = 0; i < keys.length; i += perCall) parts.push(keys.slice(i, i + perCall));
      return parts.reduce(function (p, part) {
        return p.then(function (acc) {
          return rpc(part, slice).then(function (r) { return { slot: r.slot, values: acc.values.concat(r.values) }; });
        });
      }, Promise.resolve({ slot: 0, values: [] }));
    }

    var tasks = {
      reserves: function () {
        var keys = neededReserves();
        return rpcAll(keys, L.reserve_slice).then(function (r) {
          keys.forEach(function (k, i) {
            if (r.values[i]) S.states[k] = KH.decodeReserveState(r.values[i], L.reserve_slice.offset);
          });
          return r.slot;
        });
      },
      prices: function () {
        return rpcAll(L.scope_feeds, null).then(function (r) { S.feeds = r.values; return r.slot; });
      },
      obligations: function () {
        return rpcAll(L.obligations, L.obligation_slice).then(function (r) {
          var obs = {};
          L.obligations.forEach(function (k, i) {
            obs[k] = r.values[i] ? KH.decodeObligation(r.values[i], L.obligation_slice.offset) : null;
          });
          S.obs = obs;
          return r.slot;
        });
      }
    };

    function cycle() {
      if (busy || document.hidden || Date.now() < S.pausedUntil) return;
      var due = order.filter(function (n) {
        return Date.now() - S.last[n] >= every[n] || (n === "reserves" && S.obs && missingReserves());
      });
      if (!due.length) return;
      busy = true;
      due.reduce(function (p, n) {           // one request at a time: gentle on per-IP rate limits
        return p.then(function () {
          return tasks[n]().then(function (slot) { S.last[n] = Date.now(); S.slots[n] = slot; });
        });
      }, Promise.resolve()).then(function () {
        S.fails = 0;
        S.error = null;
      }, function (e) {
        S.fails++;
        S.error = e && e.name === "AbortError" ? "timeout" : (e && e.message) || "network error";
        var wait = Math.min(300, 10 * Math.pow(2, S.fails - 1));
        if (e && e.retry) wait = Math.max(wait, Math.min(600, e.retry));
        S.pausedUntil = Date.now() + wait * 1000;
      }).then(function () {
        busy = false;
        recompute();
        render();
      });
    }

    function recompute() {
      if (!S.feeds || !S.last.reserves) return;
      var now = Date.now() / 1000, byRes = {};
      resKeys.forEach(function (k) {
        var cfg = L.reserves[k], st = S.states[k];
        var feed = cfg.scope_feed == null ? null : S.feeds[cfg.scope_feed];
        var p = KH.priceReserve(cfg, st, feed, now);
        S.prices[k] = p;
        byRes[k] = { cfg: cfg, state: st, price: p.price };
      });
      if (!S.obs) return;
      var egs = L.elevation_groups || {};
      L.obligations.forEach(function (k) {
        S.loans[k] = S.obs[k] ? KH.loanHealth(S.obs[k], byRes, egs) : null;
      });
      S.updates++;
    }

    // ---------------------------------------------------------------- formatting (mirrors render_html.py)
    function usd(x) {
      var a = Math.abs(x);
      if (a >= 1e9) return "$" + (x / 1e9).toFixed(2) + "B";
      if (a >= 1e6) return "$" + (x / 1e6).toFixed(2) + "M";
      if (a >= 1e3) return "$" + (x / 1e3).toFixed(1) + "k";
      return "$" + Math.round(x).toLocaleString("en-US");
    }
    function pct(x) { return x == null || !isFinite(x) ? "–" : (x * 100).toFixed(1) + "%"; }
    function g6(x) {                         // Python's f"{x:,.6g}"
      if (!isFinite(x)) return String(x);
      if (x === 0) return "0";
      var ex = Math.floor(Math.log10(Math.abs(Number(x.toPrecision(6)))));
      if (ex < -4 || ex >= 6) {
        var m = x.toExponential(5).split("e");
        var mant = m[0].indexOf(".") >= 0 ? m[0].replace(/0+$/, "").replace(/\.$/, "") : m[0];
        var e2 = parseInt(m[1], 10);
        return mant + "e" + (e2 < 0 ? "-" : "+") + (Math.abs(e2) < 10 ? "0" : "") + Math.abs(e2);
      }
      var s = x.toPrecision(6);
      if (s.indexOf(".") >= 0) s = s.replace(/0+$/, "").replace(/\.$/, "");
      var parts = s.split(".");
      parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ",");
      return parts.join(".");
    }
    function distBadge(dn) {
      if (dn <= 0) return "<span class='badge crit'><span aria-hidden='true'>&#x2715;</span> Liquidatable</span>";
      if (dn <= 2) return "<span class='badge warn'><span aria-hidden='true'>!</span> " + dn.toFixed(2) + "%</span>";
      return "<span class='plain'>" + dn.toFixed(2) + "%</span>";
    }
    function secs(ms) {
      var s = Math.max(0, Math.round(ms / 1000));
      return s < 90 ? s + " s" : Math.round(s / 60) + " min";
    }
    function hhmm(ts) {                      // UTC, like every other time on the page
      var d = new Date(ts * 1000);
      return ("0" + d.getUTCHours()).slice(-2) + ":" + ("0" + d.getUTCMinutes()).slice(-2) + " UTC";
    }

    // ---------------------------------------------------------------- DOM
    var flashing = [];
    function setCell(td, html, v) {
      if (!td) return;
      var sv = String(v);
      if (td.innerHTML === html && td.getAttribute("data-v") === sv) return;
      var changed = td.innerHTML !== html;
      td.innerHTML = html;
      td.setAttribute("data-v", sv);
      if (changed && !(reduceMq && reduceMq.matches)) {
        td.classList.remove("flash");
        void td.offsetWidth;                 // restart the animation
        td.classList.add("flash");
        flashing.push(td);
      }
    }
    var notes = null;
    function ensureNotes() {
      if (notes) return notes;
      notes = {};
      var kp = $(".kpis");
      if (kp && snapTs) {
        var n = el("p", "live-note");
        n.id = "live-asof";
        n.appendChild(el("span", "asof", "As of snapshot " + hhmm(snapTs)));
        n.appendChild(document.createTextNode(" · market-wide figures are recomputed only with each snapshot; live " +
          "mode updates the prices and the " + L.obligations.length + " tracked loans below."));
        kp.parentNode.insertBefore(n, kp);
        $$(".kpi", kp).forEach(function (k) { k.title = "As of snapshot " + hhmm(snapTs) + " (not live)"; });
      }
      var ph = $("#positions .card-h");
      if (ph) {
        notes.pos = el("p", "live-status");
        notes.pos.setAttribute("aria-live", "off");
        ph.appendChild(notes.pos);
      }
      notes.prices = $("#prices-sub");
      return notes;
    }

    function render() {
      if (!S.obs && !S.feeds) {
        if (S.error) { ensureNotes(); paint(); }
        return;
      }
      ensureNotes();
      liveOn = true;
      var tables = [];
      $$("tr[data-ob]").forEach(function (tr) {
        var k = tr.getAttribute("data-ob");
        if (!(k in S.loans)) return;
        var ln = S.loans[k], c = function (key) { return $("td[data-k='" + key + "']", tr); };
        if (!ln) {
          setCell(c("health"), "–", 0);
          setCell(c("dist"), "<span class='plain'>no debt now</span>", 1e9);
          setCell(c("debt"), "$0", 0);
        } else {
          var dn = Math.round(ln.distance * 1e5) / 1e3;   // like distance_pct in the snapshot (3 decimals)
          setCell(c("health"), isFinite(ln.health) ? ln.health.toFixed(4) : "–", isFinite(ln.health) ? ln.health : 0);
          setCell(c("dist"), distBadge(dn), dn);
          setCell(c("debt"), usd(ln.debt), ln.debt);
          setCell(c("coll"), usd(ln.coll), ln.coll);
          setCell(c("ltv"), pct(ln.coll ? ln.debt / ln.coll : null), ln.coll ? ln.debt / ln.coll : 0);
          setCell(c("liqltv"), pct(ln.coll ? ln.unhealthy / ln.coll : null), ln.coll ? ln.unhealthy / ln.coll : 0);
        }
        var t = tr.closest("table");
        if (t && tables.indexOf(t) < 0) tables.push(t);
      });
      // keep each list in the order its subtitle promises (closest first / largest debt first) unless the
      // reader sorted by a column, in which case keep theirs
      tables.forEach(function (t) {
        var cells = t.tBodies[0].rows.length ? t.tBodies[0].rows[0].cells : [];
        var key = t.closest("#p-big") ? "debt" : "dist", col = -1;
        for (var i = 0; i < cells.length; i++) if (cells[i].getAttribute("data-k") === key) col = i;
        sortTable(t, col, key === "debt" ? "descending" : "ascending");
      });
      $$("tr[data-res]").forEach(function (tr) {
        var p = S.prices[tr.getAttribute("data-res")];
        if (!p || p.price == null) return;
        setCell(tr.cells[2], "$" + g6(p.price), p.price);
        setCell(tr.cells[3], p.source, p.source);
        var a = p.age;
        if (tr.cells[4]) {
          tr.cells[4].textContent = a == null ? "–" : a < 3600 ? Math.round(a) + "s" : (a / 3600).toFixed(1) + "h";
          tr.cells[4].setAttribute("data-v", a == null ? 1e12 : a);
        }
      });
      setTimeout(function () {
        flashing.forEach(function (td) { td.classList.remove("flash"); });
        flashing = [];
      }, 1700);
      paint();
    }

    // pill + status lines; repainted every second so the "x s ago" stays true
    function paint() {
      var now = Date.now();
      var paused = !!S.error, hidden = document.hidden;
      var t = $(".fresh-t", fresh);
      if (paused && !liveOn) {
        liveOn = true;                       // take over the pill only to say live mode is paused
      }
      if (!liveOn) return;
      t.textContent = "";
      var sAge = snapTs ? now / 1000 - snapTs : 0;
      if (paused || hidden) {
        fresh.setAttribute("data-state", "delayed");
        t.appendChild(el("b", null, "Live paused"));
        t.appendChild(el("span", "fr-u", " · snapshot " + ago(sAge)));   // narrow screens: "Live paused" only
        var retry = Math.max(0, S.pausedUntil - now);
        fresh.title = hidden ? "Live mode pauses while this tab is hidden." :
          "Live mode could not reach " + host + " (" + S.error + "); showing the snapshot taken " +
          new Date(snapTs * 1000).toLocaleString() + ". Retrying in " + secs(retry) + ".";
      } else {
        fresh.setAttribute("data-state", "live");
        t.appendChild(el("b", null, "Live"));
        t.appendChild(document.createTextNode(" · "));
        t.appendChild(el("span", "fr-u", "prices "));
        t.appendChild(document.createTextNode(secs(now - S.last.prices) + " ago"));
        if (S.slot) t.appendChild(el("span", "fr-u", " · slot " + S.slot.toLocaleString("en-US")));
        fresh.title = "Live mode: oracle prices and the " + L.obligations.length + " tracked loans are re-read " +
          "from Solana (" + host + ") every " + every.prices / 1000 + "–" + every.obligations / 1000 + " s and " +
          "their health recomputed in your browser. Market-wide figures are from the snapshot taken " +
          new Date(snapTs * 1000).toLocaleString() + ".";
      }
      if (notes && notes.pos) {
        notes.pos.textContent = "";
        if (paused) {
          notes.pos.className = "live-status paused";
          notes.pos.appendChild(el("b", null, "Live paused"));
          notes.pos.appendChild(document.createTextNode(" · RPC unavailable; " + (S.obs ?
            "values are from the last live read, " + secs(now - S.last.obligations) + " ago" :
            "showing the snapshot values") + ". Retrying automatically."));
        } else if (S.obs) {
          notes.pos.className = "live-status";
          notes.pos.appendChild(el("b", null, "Live"));
          notes.pos.appendChild(document.createTextNode(" · health, distance, debt and collateral recomputed from " +
            "chain " + secs(now - S.last.obligations) + " ago" + (S.slots.obligations ? " (slot " +
            S.slots.obligations.toLocaleString("en-US") + ")" : "") + ". Changed values flash and the lists re-sort."));
        }
      }
      if (notes && notes.prices && S.feeds && !paused) {
        notes.prices.textContent = resKeys.length + " reserves · live Scope oracle prices, re-read every " +
          every.prices / 1000 + " s";
      }
    }

    setInterval(function () { cycle(); paint(); }, 1000);
    document.addEventListener("visibilitychange", function () { paint(); if (!document.hidden) cycle(); });
    cycle();
  })();
})();
