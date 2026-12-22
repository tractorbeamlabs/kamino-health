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
    if (!fresh || !snapTs) return;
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
      });
    });
  });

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
})();
