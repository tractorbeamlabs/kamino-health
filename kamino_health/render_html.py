"""Dashboard page rendered from a snapshot dict.

Everything a reader needs is in the server-rendered HTML (numbers, charts as HTML/SVG, tables), so the page works
without JavaScript. assets/app.js only adds: relative "updated X min ago", tooltips, the stress-chart crosshair,
table sorting/filtering, tabs, the theme toggle, a "new snapshot available" notice and live mode, which re-reads the
oracle prices and the tracked loans from Solana in the browser and recomputes their health with assets/health.js
(a port of health.py checked against it in CI). Market-wide figures always stay the snapshot's.
The snapshot itself is embedded as <script type="application/json" id="snapshot"> for anyone scraping the page,
and published separately as data/latest.json.

Every field is read defensively: a snapshot with missing sections still renders (the section is skipped).
"""
from __future__ import annotations

import calendar
import html
import json
import time
from urllib.parse import urlparse

from .render_text import usd

REPO_URL = "https://github.com/tractorbeamlabs/kamino-health"
DEFAULT_SITE_URL = "https://tractorbeamlabs.github.io/kamino-health/"
BRAND = "Tractor Beam Labs"
PRODUCT = "Kamino Loan Health"
DESCRIPTION = ("Independent, open-source monitor of Kamino Lend liquidation risk on Solana: debt by distance to "
               "the liquidation line, stress tests, asset-pair concentration and the riskiest positions, rebuilt "
               "from on-chain data about every 15 minutes.")

STRESS_COLORS = ["var(--s1)", "var(--s2)", "var(--s3)", "var(--s4)", "var(--s5)"]


# ---------------------------------------------------------------- small helpers
def e(x) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def num(x) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def money(x) -> str:
    return "–" if x is None else usd(num(x))


def axis_money(v: float) -> str:
    """Clean compact axis tick: $0, $50M, $12.5M, $1.5B."""
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if abs(v) >= div:
            return f"${v / div:g}{suf}"
    return f"${v:g}"


def count(x) -> str:
    return "–" if x is None else f"{int(num(x)):,}"


def pct(x, digits: int = 1) -> str:
    return "–" if x is None else f"{num(x) * 100:.{digits}f}%"


def tip(title: str, rows) -> str:
    """data-tt attribute (JSON) read by app.js; values are inserted with textContent there."""
    return e(json.dumps({"t": title, "r": [[str(k), str(v)] for k, v in rows]}, ensure_ascii=False))


def short_addr(a: str) -> str:
    a = a or ""
    return a if len(a) <= 12 else f"{a[:4]}…{a[-4:]}"


def nice_step(vmax: float, target: int = 4) -> float:
    if vmax <= 0:
        return 1.0
    raw = vmax / target
    mag = 10 ** int(f"{raw:e}".split("e")[1])
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * mag:
            return m * mag
    return 10 * mag


def ts_of(s: dict):
    if s.get("ts"):
        return int(num(s["ts"]))
    try:
        return calendar.timegm(time.strptime(s.get("generated_at") or "", "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, OverflowError):
        return None


def human_utc(s: dict) -> str:
    g = s.get("generated_at") or ""
    return g.replace("T", " ").replace("Z", " UTC") if g else "unknown time"


def card(title: str, sub: str, body: str, table: str = "", cid: str = "c", extra_cls: str = "") -> str:
    tv = (f"<details class='tableview'><summary>Table view</summary><div class='scroll'>{table}</div></details>"
          if table else "")
    subp = f"<p class='card-sub'>{sub}</p>" if sub else ""
    return (f"<section class='card {extra_cls}' id='{cid}' aria-labelledby='{cid}-h'>"
            f"<header class='card-h'><h2 id='{cid}-h'>{title}</h2>{subp}</header>{body}{tv}</section>")


def legend(items) -> str:
    return ("<ul class='legend' aria-label='Legend'>" +
            "".join(f"<li><span class='key' style='background:{c}'></span>{e(lbl)}</li>" for lbl, c in items) + "</ul>")


def simple_table(head, rows, cls: str = "", row_attrs=None) -> str:
    """head: [(label, numeric?)]; rows: list of list of (display_html, sort_value); row_attrs: optional extra
    attribute HTML per row."""
    th = "".join(f"<th scope='col' class='{'num' if isnum else ''}'>{e(h)}</th>" for h, isnum in head)
    body = []
    for i, r in enumerate(rows):
        tds = "".join(f"<td class='{'num' if isnum else ''}' data-v='{e(sv)}'>{disp}</td>"
                      for (h, isnum), (disp, sv) in zip(head, r))
        attrs = row_attrs[i] if row_attrs else ""
        body.append(f"<tr{attrs}>{tds}</tr>")
    return f"<table class='data {cls}'><thead><tr>{th}</tr></thead><tbody>{''.join(body)}</tbody></table>"


# ---------------------------------------------------------------- KPI tiles
def kpis(s: dict) -> str:
    t = s.get("totals") or {}
    params = s.get("params") or {}
    w = {x.get("within_pct"): x for x in s.get("within") or []}
    liq = t.get("liquidatable_now") or {}
    uw = t.get("underwater") or {}
    debt, coll = num(t.get("debt_usd")), num(t.get("collateral_usd"))
    min_debt = num(params.get("min_debt_usd", 10))
    tiles = [("hero", "Total debt", money(t.get("debt_usd")),
              f"{count(t.get('loans'))} loans with debt ≥ ${min_debt:,.0f}", None),
             ("", "Total collateral", money(t.get("collateral_usd")),
              f"Debt ÷ collateral {pct(debt / coll) if coll else '–'}", None)]
    for k in (5, 10):
        if k in w:
            x = w[k]
            d = num(x.get("debt_usd"))
            note = f"{count(x.get('loans'))} loans"
            if d:
                note += f" · {pct(num(x.get('correlated_debt_usd')) / d, 0)} same-asset loops"
            tiles.append(("", f"Within {k}% of liquidation", money(d), note, None))
    if liq:
        n = int(num(liq.get("loans")))
        tiles.append(("", "Liquidatable now", money(liq.get("debt_usd")), f"{count(n)} loans",
                      ("crit", "Open to liquidation") if n else ("good", "None right now")))
    if uw:
        n = int(num(uw.get("loans")))
        tiles.append(("", "Underwater shortfall", money(uw.get("shortfall_usd")),
                      f"{count(n)} loans with debt > collateral",
                      ("crit", "Bad-debt risk") if n else ("good", "None right now")))
    for sc in (s.get("stress") or {}).get("scenarios") or []:
        rows = {r.get("drop_pct"): r for r in sc.get("rows") or []}
        if 30 in rows:
            r = rows[30]
            tiles.append(("", f"Stress: {sc.get('name', 'prices')} −30%", money(r.get("debt_usd")),
                          f"would become liquidatable · {count(r.get('loans'))} loans · estimate", None))
            break
    res = s.get("reserves") or []
    ages = sorted(num(r["price_age_s"]) for r in res if r.get("price_age_s") is not None)
    if ages:
        tiles.append(("", "Oracle prices", f"{len(res)} assets",
                      f"median price age {ages[len(ages) // 2]:.0f}s at snapshot", None))

    out = ["<section class='kpis' aria-label='Headline numbers'>"]
    for cls, label, value, note, status in tiles:
        badge = ""
        if status:
            icon = "&#x2715;" if status[0] == "crit" else "&#x2713;"
            badge = f"<span class='badge {status[0]}'><span aria-hidden='true'>{icon}</span> {e(status[1])}</span>"
        out.append(f"<div class='kpi {cls}'><div class='kpi-l'>{e(label)}</div><div class='kpi-v'>{e(value)}</div>"
                   f"<div class='kpi-n'>{e(note)}</div>{badge}</div>")
    out.append("</section>")
    return "".join(out)


# ---------------------------------------------------------------- bar charts (HTML, reflow on any width)
def bar_row(label_html: str, segs, total_label: str, meta: str, vmax: float, tt: str) -> str:
    """segs: [(value, css color)] stacked left to right; widths relative to vmax."""
    tot = sum(v for v, _ in segs if v > 0)
    parts = "".join(f"<span class='seg' style='flex:{v / tot:.4f} 1 0;background:{c}'></span>"
                    for v, c in segs if v > 0) if tot else ""
    frac = tot / vmax if vmax > 0 else 0
    return (f"<div class='brow' role='listitem' tabindex='0' data-tt='{tt}'><span class='blabel'>{label_html}</span>"
            f"<span class='btrack'><span class='bfill' style='--f:{frac:.4f}'>{parts}</span><span class='bval'>{e(total_label)}</span>"
            f"</span><span class='bmeta'>{e(meta)}</span></div>")


def bands_card(s: dict) -> str:
    bands = s.get("bands") or []
    if not bands:
        return ""
    vmax = max((num(b.get("debt_usd")) for b in bands), default=0)
    rows = []
    for b in bands:
        lab = str(b.get("label", "")).replace("-", "–")
        d, n = num(b.get("debt_usd")), int(num(b.get("loans")))
        color = "var(--crit)" if b.get("label") == "liquidatable now" else "var(--s1)"
        tt = tip(lab, [("Debt", money(d)), ("Loans", count(n)), ("Collateral", money(b.get("collateral_usd")))])
        rows.append(bar_row(e(lab[:1].upper() + lab[1:]), [(d, color)], money(d), f"{count(n)} loans", vmax, tt))
    body = f"<div class='bars' role='list'>{''.join(rows)}</div>"
    table = simple_table([("Distance to line", False), ("Loans", True), ("Debt", True), ("Collateral", True)],
                         [[(e(b.get("label")), i), (count(b.get("loans")), num(b.get("loans"))),
                           (money(b.get("debt_usd")), num(b.get("debt_usd"))),
                           (money(b.get("collateral_usd")), num(b.get("collateral_usd")))] for i, b in enumerate(bands)])
    return card("Debt by distance to liquidation",
                "Distance = 1 − health. For a loan with stablecoin debt it is the collateral price drop that makes it "
                "liquidatable.", body, table, "bands")


def loops_card(s: dict) -> str:
    within = s.get("within") or []
    if not within:
        return ""
    vmax = max((num(w.get("debt_usd")) for w in within), default=0)
    rows, trows = [], []
    for w in within:
        d = num(w.get("debt_usd"))
        loops = min(d, num(w.get("correlated_debt_usd")))
        other = d - loops
        k = w.get("within_pct")
        tt = tip(f"Within {k}% of the line", [("Total debt", money(d)), ("Same-asset loops", money(loops)),
                                             ("Price-sensitive", money(other)), ("Loans", count(w.get("loans")))])
        rows.append(bar_row(f"Within {e(k)}%", [(loops, "var(--s1)"), (other, "var(--s2)")], money(d),
                            f"{count(w.get('loans'))} loans", vmax, tt))
        trows.append([(f"{e(k)}%", num(k)), (count(w.get("loans")), num(w.get("loans"))), (money(d), d),
                      (money(loops), loops), (money(other), other)])
    body = (legend([("Same-asset loops", "var(--s1)"), ("Price-sensitive loans", "var(--s2)")]) +
            f"<div class='bars' role='list'>{''.join(rows)}</div>")
    table = simple_table([("Within", False), ("Loans", True), ("Debt", True), ("Same-asset loops", True),
                          ("Price-sensitive", True)], trows)
    return card("What kind of debt sits near the line",
                "Cumulative, excluding loans already liquidatable. A same-asset loop (an LST borrowing SOL, a "
                "stablecoin borrowing a stablecoin) moves with the rate or peg between the two assets, not with USD "
                "prices.", body, table, "loops")


def pairs_card(s: dict) -> str:
    pairs = s.get("by_pair") or []
    if not pairs:
        return ""
    top = pairs[:10]
    any_liq = any(num(p.get("liquidatable_usd")) > 0 for p in pairs)

    def segs(p):
        w2, w5, w10 = num(p.get("within_2pct_usd")), num(p.get("within_5pct_usd")), num(p.get("within_10pct_usd"))
        return [(num(p.get("liquidatable_usd")), "var(--crit)"), (w2, "var(--o1)"),
                (max(0.0, w5 - w2), "var(--o2)"), (max(0.0, w10 - w5), "var(--o3)")]

    vmax = max((sum(v for v, _ in segs(p)) for p in top), default=0)
    rows = []
    for p in top:
        sg = segs(p)
        tot = sum(v for v, _ in sg)
        name = f"{p.get('collateral', '?')} → {p.get('debt', '?')}"
        loop = " <span class='tag'>loop</span>" if p.get("correlated") else ""
        tt = tip(name, [("At-risk debt (≤ 10%)", money(tot)), ("Liquidatable now", money(sg[0][0])),
                        ("Within 2%", money(sg[1][0])), ("2–5%", money(sg[2][0])), ("5–10%", money(sg[3][0])),
                        ("Pair total debt", money(p.get("debt_usd"))), ("Loans", count(p.get("loans")))])
        rows.append(bar_row(f"<span class='pair'>{e(name)}</span>{loop}", sg, money(tot),
                            f"of {money(p.get('debt_usd'))}", vmax, tt))
    leg = ([("Liquidatable now", "var(--crit)")] if any_liq else []) + \
        [("Within 2%", "var(--o1)"), ("2–5%", "var(--o2)"), ("5–10%", "var(--o3)")]
    body = legend(leg) + f"<div class='bars pairs' role='list'>{''.join(rows)}</div>"
    head = [("Collateral → debt", False), ("Loop", False), ("Loans", True), ("Total debt", True),
            ("Liquidatable", True), ("< 2%", True), ("< 5%", True), ("< 10%", True)]
    trows = [[(e(f"{p.get('collateral', '?')} → {p.get('debt', '?')}"), f"{p.get('collateral')}>{p.get('debt')}"),
              ("yes" if p.get("correlated") else "no", 1 if p.get("correlated") else 0),
              (count(p.get("loans")), num(p.get("loans"))), (money(p.get("debt_usd")), num(p.get("debt_usd"))),
              (money(p.get("liquidatable_usd")), num(p.get("liquidatable_usd"))),
              (money(p.get("within_2pct_usd")), num(p.get("within_2pct_usd"))),
              (money(p.get("within_5pct_usd")), num(p.get("within_5pct_usd"))),
              (money(p.get("within_10pct_usd")), num(p.get("within_10pct_usd")))] for p in pairs]
    return card("Where the at-risk debt is: top asset pairs",
                "Debt within 10% of the line, by each loan's largest collateral → largest debt asset, split by how "
                "close it is. Bar end: at-risk debt; right: the pair's total debt.",
                body, simple_table(head, trows, "sortable"), "pairs", "wide")


# ---------------------------------------------------------------- stress line chart (SVG + HTML axis labels)
def stress_card(s: dict) -> str:
    st = s.get("stress") or {}
    scen = [sc for sc in st.get("scenarios") or [] if sc.get("rows")][:len(STRESS_COLORS)]
    shocks = [x for x in st.get("shocks_pct") or [] if isinstance(x, (int, float))]
    if not scen or not shocks:
        return ""
    base = num(((s.get("totals") or {}).get("liquidatable_now") or {}).get("debt_usd"))
    xs = [0] + shocks
    xmax = max(xs) or 1
    series = []
    for i, sc in enumerate(scen):
        rows = {r.get("drop_pct"): r for r in sc["rows"]}
        ys = [base] + [num(rows[x].get("debt_usd")) if x in rows else None for x in shocks]
        series.append({"name": sc.get("name") or f"Scenario {i + 1}", "color": STRESS_COLORS[i], "ys": ys})
    ymax_data = max((y for sr in series for y in sr["ys"] if y is not None), default=0)
    step = nice_step(ymax_data)
    ymax = step * max(1, -(-ymax_data // step)) if ymax_data else step

    def X(x):
        return 1000 * x / xmax

    def Y(y):
        return 1000 - 1000 * y / ymax

    grid, ylab = [], []
    k = 0
    while k * step <= ymax + 1e-9:
        y = Y(k * step)
        grid.append(f"<line x1='0' x2='1000' y1='{y:.1f}' y2='{y:.1f}' class='{'axis' if k == 0 else 'grid'}'/>")
        ylab.append(f"<span class='ytick' style='top:{y / 10:.2f}%'>{e(axis_money(k * step))}</span>")
        k += 1
    xlab = "".join(f"<span class='xtick{'' if x % 10 == 0 else ' minor'}' style='left:{X(x) / 10:.2f}%'>{'0%' if x == 0 else f'−{x}%'}</span>"
                   for x in xs)
    lines = "".join(
        "<polyline class='line' style='stroke:{}' points='{}'/>".format(
            sr["color"], " ".join(f"{X(x):.1f},{Y(y):.1f}" for x, y in zip(xs, sr["ys"]) if y is not None))
        for sr in series)
    data = e(json.dumps({"xmax": xmax, "ymax": ymax, "xs": xs,
                         "series": [{"n": sr["name"], "c": sr["color"], "y": sr["ys"],
                                     "f": [money(y) if y is not None else "–" for y in sr["ys"]]} for sr in series]},
                        ensure_ascii=False))
    aria = (f"Line chart: debt that would be liquidatable at price falls from 0 to {xmax}% for {len(series)} "
            "scenarios. Exact values are in the table view below.")
    body = (legend([(sr["name"], sr["color"]) for sr in series]) +
            f"<figure class='lc' role='img' tabindex='0' data-chart='{data}' aria-label='{e(aria)}'>"
            f"<div class='lc-y' aria-hidden='true'>{''.join(ylab)}</div><div class='lc-plot'>"
            f"<svg viewBox='0 0 1000 1000' preserveAspectRatio='none' aria-hidden='true' focusable='false'>"
            f"{''.join(grid)}{lines}</svg><div class='lc-x' aria-hidden='true'>{xlab}</div></div></figure>"
            "<p class='axis-title'>Price fall of the named assets (others unchanged) → liquidatable debt</p>")

    # table view: heat table, one hue, darker = more debt
    vmax = max((num(r.get("debt_usd")) for sc in scen for r in sc["rows"]), default=0)
    th = "".join(f"<th scope='col' class='num'>−{e(x)}%</th>" for x in shocks)
    trs = []
    for sc in scen:
        rows = {r.get("drop_pct"): r for r in sc["rows"]}
        tds = []
        for x in shocks:
            r = rows.get(x)
            if not r:
                tds.append("<td class='num'>–</td>")
                continue
            v = num(r.get("debt_usd"))
            q = min(4, int(v / vmax * 4 + 0.5)) + 1 if vmax > 0 and v > 0 else 0
            tds.append(f"<td class='num heat q{q}'>{e(money(v))}<small>{count(r.get('new_loans'))} new</small></td>")
        trs.append(f"<tr><th scope='row'>{e(sc.get('name'))}</th>{''.join(tds)}</tr>")
    table = (f"<table class='data heatt'><thead><tr><th scope='col'>Scenario</th>{th}</tr></thead>"
             f"<tbody>{''.join(trs)}</tbody></table><p class='fine'>Cells: total liquidatable debt at the shocked "
             "prices; below it, loans that become newly liquidatable.</p>")
    note = str(st.get("note") or "")
    sub = "Static estimate that recomputes every loan's health at shocked prices."
    if note:
        sub += f" {e(note[:1].upper() + note[1:])}."
    return card("Stress test: debt that becomes liquidatable if prices fall", sub, body, table, "stress", "wide")


# ---------------------------------------------------------------- positions
def position_rows(rows, with_ltv: bool) -> str:
    out = []
    for x in rows:
        ob = str(x.get("obligation") or "")
        d = x.get("distance_pct")
        dn = num(d)
        if d is None:
            badge = "–"
        elif dn <= 0:
            badge = "<span class='badge crit'><span aria-hidden='true'>&#x2715;</span> Liquidatable</span>"
        elif dn <= 2:
            badge = f"<span class='badge warn'><span aria-hidden='true'>!</span> {dn:.2f}%</span>"
        else:
            badge = f"<span class='plain'>{dn:.2f}%</span>"
        coll = "+".join(x.get("collateral_assets") or [])
        debt = "+".join(x.get("debt_assets") or [])
        loop = bool(x.get("correlated"))
        search = f"{ob} {coll} {debt} {'loop' if loop else ''}".lower()
        cells = [
            (f"<a href='https://solscan.io/account/{e(ob)}' rel='noopener' target='_blank' title='{e(ob)}'>"
             f"<code>{e(short_addr(ob))}</code><span class='sr'> (opens Solscan)</span></a>", ob, ""),
            (f"{num(x['health']):.4f}" if x.get("health") is not None else "–", num(x.get("health")), "num", "health"),
            (badge, dn, "num", "dist"),
            (money(x.get("debt_usd")), num(x.get("debt_usd")), "num", "debt"),
        ]
        if with_ltv:
            cells += [(money(x.get("collateral_usd")), num(x.get("collateral_usd")), "num", "coll"),
                      (pct(x.get("ltv")), num(x.get("ltv")), "num", "ltv"),
                      (pct(x.get("liquidation_ltv")), num(x.get("liquidation_ltv")), "num", "liqltv")]
        cells.append((f"{e(coll)} → {e(debt)}" + (" <span class='tag'>loop</span>" if loop else ""),
                      f"{coll}>{debt}", "assets"))
        # data-k marks the cells live mode (app.js) recomputes in the browser
        tds = ""
        for c in cells:
            k = f" data-k='{c[3]}'" if len(c) > 3 else ""
            tds += f"<td class='{c[2]}'{k} data-v='{e(c[1])}'>{c[0]}</td>"
        out.append(f"<tr data-ob='{e(ob)}' data-s='{e(search)}' data-loop='{1 if loop else 0}'>{tds}</tr>")
    return "".join(out)


def positions_section(s: dict) -> str:
    params = s.get("params") or {}
    top = s.get("top_loans") or []
    big = s.get("biggest_near_line") or []
    if not top and not big:
        return ""

    def panel(rows, with_ltv, pid, title, sub, active):
        head = [("Obligation", False), ("Health", True), ("To line", True), ("Debt", True)]
        if with_ltv:
            head += [("Collateral", True), ("LTV", True), ("Liq. LTV", True)]
        head += [("Collateral → debt", False)]
        th = "".join(f"<th scope='col' class='{'num' if n else ''}'>{e(h)}</th>" for h, n in head)
        inactive = "" if active else " data-inactive"
        return (f"<div class='tabpanel' id='{pid}' role='tabpanel' aria-labelledby='{pid}-t'{inactive}>"
                f"<h3 class='panel-h'>{e(title)}</h3><p class='card-sub'>{e(sub)}</p><div class='scroll'>"
                f"<table class='data sortable positions'><thead><tr>{th}</tr></thead>"
                f"<tbody>{position_rows(rows, with_ltv)}</tbody></table></div>"
                "<p class='empty' hidden>No positions match the filter.</p></div>")

    panels, tabs = [], []
    if top:
        tabs.append(("p-close", f"Closest to liquidation ({len(top)})"))
        panels.append(panel(top, True, "p-close", "Closest loans to liquidation",
                            f"Loans with at least ${num(params.get('big_loan_usd', 1000)):,.0f} of debt within 10% of "
                            "the line, closest first.", True))
    if big:
        tabs.append(("p-big", f"Largest near the line ({len(big)})"))
        panels.append(panel(big, False, "p-big", "Biggest loans within 5% of the line", "Largest debt first.", not top))
    tabbar = "<div class='tabs' role='tablist' aria-label='Position lists' hidden>" + "".join(
        f"<button type='button' role='tab' id='{t}-t' aria-controls='{t}' aria-selected='{'true' if i == 0 else 'false'}'"
        f"{'' if i == 0 else ' tabindex=-1'}>{e(lbl)}</button>" for i, (t, lbl) in enumerate(tabs)) + "</div>"
    filters = ("<div class='filters' hidden><label class='search'><span class='sr'>Filter positions</span>"
               "<svg viewBox='0 0 20 20' aria-hidden='true'><path fill='currentColor' d='M8.5 3a5.5 5.5 0 0 1 4.38 "
               "8.83l3.65 3.64-1.06 1.06-3.64-3.65A5.5 5.5 0 1 1 8.5 3Zm0 1.5a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z'/></svg>"
               "<input type='search' id='pos-q' placeholder='Filter by asset or address' autocomplete='off'></label>"
               "<label class='check'><input type='checkbox' id='pos-loops'> Hide same-asset loops</label>"
               "<span class='fcount' id='pos-count' aria-live='polite'></span></div>")
    return (f"<section class='card wide' id='positions' aria-labelledby='positions-h'><header class='card-h'>"
            f"<h2 id='positions-h'>Riskiest positions</h2><p class='card-sub'>Individual obligations (borrowing "
            f"accounts), linked to Solscan. Click a column header to sort.</p></header>{tabbar}{filters}"
            f"{''.join(panels)}</section>")


def reserves_section(s: dict) -> str:
    res = s.get("reserves") or []
    if not res:
        return ""

    def age(a):
        if a is None:
            return "–"
        a = num(a)
        return f"{a:.0f}s" if a < 3600 else f"{a / 3600:.1f}h"

    rows = [[(f"<b>{e(r.get('symbol'))}</b>", str(r.get("symbol", "")).lower()),
             (e(r.get("family")), r.get("family") or ""),
             (f"${num(r.get('price_usd')):,.6g}" if r.get("price_usd") is not None else "–", num(r.get("price_usd"))),
             (e(r.get("price_source") or "–"), r.get("price_source") or ""),
             (age(r.get("price_age_s")), num(r.get("price_age_s")) if r.get("price_age_s") is not None else 1e12),
             (pct(r.get("liquidation_threshold"), 0), num(r.get("liquidation_threshold"))),
             (f"{num(r.get('borrow_factor')):.2f}" if r.get("borrow_factor") is not None else "–",
              num(r.get("borrow_factor")))] for r in res]
    t = simple_table([("Asset", False), ("Family", False), ("Price (USD)", True), ("Source", False),
                      ("Oracle age", True), ("Liq. threshold", True), ("Borrow factor", True)], rows, "sortable",
                     [f" data-res='{e(r.get('reserve'))}'" for r in res])
    return (f"<section class='card wide' id='prices' aria-labelledby='prices-h'><details class='fold'>"
            f"<summary><span><h2 id='prices-h'>Prices and risk parameters used</h2><span class='card-sub' "
            f"id='prices-sub'>{len(res)} reserves · Scope oracle prices read at the same moment as the loans</span>"
            f"</span></summary>"
            f"<div class='scroll'>{t}</div></details></section>")


# ---------------------------------------------------------------- method / API
def live_line(s: dict) -> str:
    lv = s.get("live") or {}
    if not lv.get("rpc"):
        return ""
    cad = lv.get("cadence_s") or {}
    host = urlparse(str(lv["rpc"])).hostname or "a public RPC"
    n = len(lv.get("obligations") or [])
    return (f"<p class='fine live-how'><b>How live mode works.</b> Between snapshots your browser re-reads the Scope "
            f"oracle prices about every {int(num(cad.get('prices', 10)))} s and the {n} loans listed under Riskiest "
            f"positions about every {int(num(cad.get('obligations', 15)))} s straight from Solana "
            f"(<code>getMultipleAccounts</code> on {e(host)}, only the bytes the math needs; reserve interest rates "
            f"and cToken rates every {int(num(cad.get('reserves', 60)))} s), then recomputes their health with the "
            "same formula in JavaScript, checked against the Python in CI. Market-wide totals, bands and the stress "
            "test are not recomputed and stay as of the snapshot. It pauses while the tab is hidden and falls back "
            "to the snapshot if the RPC is unavailable; without JavaScript the page shows the snapshot.</p>")


def method_section(s: dict) -> str:
    shocks = (s.get("stress") or {}).get("shocks_pct") or []
    shock_txt = ", ".join(f"{x}%" for x in shocks) or "a set of steps"
    min_debt = num((s.get("params") or {}).get("min_debt_usd", 10))
    label = e((s.get("market") or {}).get("label") or "Main")
    return f"""
<section class='method' id='method' aria-labelledby='method-h'>
 <h2 class='sec-h' id='method-h'>How it works</h2>
 <div class='mgrid'>
  <article class='card step'><span class='stepn' aria-hidden='true'>1</span><h3>Read the chain</h3><p>Each snapshot
   reads the lending market, all reserves, the Scope oracle accounts and every obligation with debt directly from
   Solana in 5 RPC calls. No private indexer, no third-party API.</p></article>
  <article class='card step'><span class='stepn' aria-hidden='true'>2</span><h3>Score every loan</h3><p
   class='formula'>health = Σ debt × price × borrow factor ÷ Σ collateral × price × liq. threshold</p><p>A loan is
   liquidatable at health ≥ 1. Debt is accrued to now; collateral is converted from cTokens at the current rate;
   elevation-group loans use the group's threshold.</p></article>
  <article class='card step'><span class='stepn' aria-hidden='true'>3</span><h3>Aggregate</h3><p>Loans are grouped by
   distance to the line (1 − health), by asset pair and by same-asset loop vs price-sensitive. Loans under
   ${min_debt:,.0f} of debt are counted separately as dust.</p></article>
  <article class='card step'><span class='stepn' aria-hidden='true'>4</span><h3>Stress</h3><p>Each loan's collateral
   and debt are split by asset family (SOL, LST, BTC, ETH, stablecoins, other). A scenario lowers the chosen families'
   prices by {shock_txt} and recomputes every loan's health.</p></article>
 </div>
 <div class='card limits'><h3>Limits: read before citing</h3><ul>
  <li><b>The stress test is static.</b> It applies the shock instantly and does not model the liquidations
   themselves, cascading price impact, borrower top-ups or oracle behaviour during a crash. Treat it as an estimate.</li>
  <li><b>Asset pair</b> is each loan's largest collateral asset → largest debt asset. Families are assigned from
   reserve symbols, so unusual new listings count as “other” until the list is updated.</li>
  <li><b>Oracle prices</b> are the Scope values stored on chain at snapshot time and can lag their source by tens of
   seconds; every price's age is listed above.</li>
  <li>Not modelled: auto-deleverage, deposit/borrow limits, obligation orders, liquidation bonus and close factor.</li>
  <li>One market ({label}) is tracked. Snapshot only: nothing is stored between runs.</li>
 </ul><p class='fine'>Verification: the repository's <code>validate</code> command cross-checks this health
 computation against Kamino's public API, and offline unit tests check decoding, interest accrual, elevation groups
 and the stress math. Method and results: <a href='{REPO_URL}#verification'>README</a>.</p>{live_line(s)}</div>
</section>"""


def api_section(s: dict, site_url: str) -> str:
    schema = e(s.get("schema") or "kamino-health/1")
    return f"""
<section class='card wide api' id='api' aria-labelledby='api-h'>
 <header class='card-h'><h2 id='api-h'>Open data API</h2><p class='card-sub'>Everything on this page is published as
 JSON with a stable, documented schema (<code>{schema}</code>), refreshed with every snapshot. Free to use; please
 cite the source.</p></header>
 <div class='apigrid'>
  <a class='endpoint' href='data/latest.json'><span class='kpi-l'>Latest snapshot</span><code>GET {e(site_url)}data/latest.json</code></a>
  <a class='endpoint' href='{REPO_URL}#snapshot-format-kamino-health1'><span class='kpi-l'>Schema and source</span><code>github.com/tractorbeamlabs/kamino-health</code></a>
 </div>
 <pre class='code'><code>curl -s {e(site_url)}data/latest.json | jq '.totals'</code></pre>
</section>"""


# ---------------------------------------------------------------- page shell
LOGO = ("<svg class='logo' viewBox='0 0 32 32' aria-hidden='true' focusable='false'><rect width='32' height='32' rx='8' "
        "fill='#0f1b2d'/><path d='M12.6 13.5h6.8L24.5 27h-17z' fill='#338ced' opacity='.45'/><path d='M14.4 13.5h3.2L20.4 "
        "27h-8.8z' fill='#84b9f3' opacity='.75'/><ellipse cx='16' cy='11.2' rx='9' ry='3.1' fill='#fff'/><path d='M12 "
        "10a4 3.4 0 0 1 8 0z' fill='#cce3fd'/><rect x='14' y='19.6' width='4' height='4' rx='1' fill='#fff'/></svg>")


LOST = ("<svg class='lost' viewBox='0 0 220 220' aria-hidden='true' focusable='false'>"
        "<circle cx='110' cy='110' r='104' fill='#0f1b2d'/>"
        "<g fill='#fff'><circle cx='46' cy='62' r='1.4'/><circle cx='172' cy='48' r='1.2'/><circle cx='160' cy='150' "
        "r='1.5'/><circle cx='58' cy='160' r='1.1'/><circle cx='100' cy='30' r='1'/><circle cx='190' cy='106' r='1'/></g>"
        "<g class='ufo'><path d='M98 92h24l40 92H58z' fill='#338ced' opacity='.25'/><path d='M104 92h12l20 92H84z' "
        "fill='#84b9f3' opacity='.35'/><ellipse cx='110' cy='86' rx='38' ry='12' fill='#fff'/><path d='M93 81a17 15 0 0 1 "
        "34 0z' fill='#cce3fd'/></g><text x='110' y='170' text-anchor='middle' font-size='34' font-weight='700' "
        "fill='#cce3fd' font-family='system-ui,sans-serif' opacity='.85'>?</text></svg>")


def head(title: str, site_url: str, v: dict, desc: str = DESCRIPTION, base: str = "", refresh_s=None,
         noindex: bool = False) -> str:
    def a(p):
        return f"{base}{p}?v={v[p]}" if v.get(p) else f"{base}{p}"
    refresh = f"<noscript><meta http-equiv='refresh' content='{int(refresh_s)}'></noscript>" if refresh_s else ""
    robots = "<meta name='robots' content='noindex'>" if noindex else f"<link rel='canonical' href='{e(site_url)}'>"
    return f"""<!DOCTYPE html>
<html lang='en'>
<head>
<meta charset='utf-8'>
<meta name='viewport' content='width=device-width,initial-scale=1,viewport-fit=cover'>
<title>{e(title)}</title>
<meta name='description' content='{e(desc)}'>
{robots}
<meta name='color-scheme' content='light dark'>
<meta name='theme-color' media='(prefers-color-scheme: light)' content='#f5f6f8'>
<meta name='theme-color' media='(prefers-color-scheme: dark)' content='#0b0c0e'>
<meta name='application-name' content='{e(PRODUCT)}'>
<meta name='apple-mobile-web-app-title' content='Loan Health'>
<meta property='og:type' content='website'>
<meta property='og:site_name' content='{e(BRAND)}'>
<meta property='og:title' content='{e(title)}'>
<meta property='og:description' content='{e(desc)}'>
<meta property='og:url' content='{e(site_url)}'>
<meta property='og:image' content='{e(site_url)}assets/og.png'>
<meta property='og:image:width' content='1200'>
<meta property='og:image:height' content='630'>
<meta property='og:image:alt' content='{e(PRODUCT)}: independent Kamino Lend liquidation-risk dashboard by {e(BRAND)}'>
<meta name='twitter:card' content='summary_large_image'>
<meta name='twitter:title' content='{e(title)}'>
<meta name='twitter:description' content='{e(desc)}'>
<meta name='twitter:image' content='{e(site_url)}assets/og.png'>
<link rel='icon' href='{base}favicon.svg' type='image/svg+xml'>
<link rel='icon' href='{base}assets/favicon-32.png' sizes='32x32' type='image/png'>
<link rel='apple-touch-icon' href='{base}assets/apple-touch-icon.png'>
<link rel='manifest' href='{base}site.webmanifest'>
<link rel='alternate' type='application/json' href='{base}data/latest.json' title='Latest snapshot (JSON)'>
<link rel='stylesheet' href='{a("assets/app.css")}'>
<script>try{{var t=localStorage.getItem('kh-theme');if(t)document.documentElement.dataset.theme=t}}catch(e){{}}document.documentElement.classList.add('js')</script>
{refresh}
</head>"""


def topbar(s, base: str = "") -> str:
    fresh, nav = "", ""
    if s is not None:
        fresh = (f"<div class='fresh' id='fresh' data-ts='{ts_of(s) or ''}'><span class='dot' aria-hidden='true'>"
                 f"</span><span class='fresh-t'>Snapshot <time datetime='{e(s.get('generated_at') or '')}'>"
                 f"{e(human_utc(s))}</time></span></div>")
        nav = ("<nav class='nav' aria-label='Sections'><a href='#overview'>Overview</a><a href='#stress'>Stress test</a>"
               "<a href='#positions'>Positions</a><a href='#method'>Method</a><a href='#api'>API</a>"
               "<a href='jupiter/'>Jupiter Lend <small>beta</small></a></nav>")
    return f"""<a class='skip' href='#main'>Skip to content</a><div class='beam' aria-hidden='true'></div>
<header class='top'><div class='top-in'>
 <a class='brand' href='{base or './'}'>{LOGO}<span><b>{e(PRODUCT)}</b><small>by {e(BRAND)}</small></span></a>
 {nav}
 <div class='top-r'>{fresh}
  <a class='iconbtn' href='{REPO_URL}' aria-label='Source code on GitHub' title='Source code on GitHub'><svg viewBox='0 0 16 16' aria-hidden='true' focusable='false'><path fill='currentColor' d='M8 0a8 8 0 0 0-2.53 15.59c.4.07.55-.17.55-.38v-1.33c-2.23.48-2.7-1.07-2.7-1.07-.36-.92-.89-1.17-.89-1.17-.73-.5.06-.49.06-.49.8.06 1.23.83 1.23.83.72 1.22 1.88.87 2.34.66.07-.52.28-.87.5-1.07-1.78-.2-3.65-.89-3.65-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82a7.6 7.6 0 0 1 4 0c1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.28.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48v2.2c0 .21.15.46.55.38A8 8 0 0 0 8 0Z'/></svg></a>
  <button class='iconbtn' id='theme' type='button' aria-label='Switch to dark theme' title='Switch theme' hidden><svg class='i-moon' viewBox='0 0 24 24' aria-hidden='true' focusable='false'><path fill='currentColor' d='M12 3a9 9 0 1 0 9 9c0-.46-.04-.92-.1-1.36a5.4 5.4 0 0 1-9.54-5.54A9.1 9.1 0 0 0 12 3Z'/></svg><svg class='i-sun' viewBox='0 0 24 24' aria-hidden='true' focusable='false'><circle cx='12' cy='12' r='4.2' fill='currentColor'/><path stroke='currentColor' stroke-width='2' stroke-linecap='round' d='M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4'/></svg></button>
 </div>
</div></header>"""


def footer(s, base: str = "") -> str:
    stamp = ""
    if s is not None:
        stamp = (f"<p>Snapshot {e(human_utc(s))} · slot {count(s.get('slot'))} · schema "
                 f"<code>{e(s.get('schema') or '')}</code> · rebuilt about every 15 minutes by GitHub Actions.</p>")
    return f"""<footer class='foot'><div class='foot-in'>
 <div class='foot-brand'>{LOGO}<div><b>{e(BRAND)}</b><p class='tagline'>Beaming on-chain risk into view.</p><p>Open-source risk transparency tools for Solana.</p></div></div>
 <div class='foot-cols'>
  <div><h2>Project</h2><a href='{REPO_URL}'>Source code on GitHub</a><a href='{REPO_URL}#readme'>Documentation</a><a href='{REPO_URL}/blob/main/LICENSE'>MIT License</a></div>
  <div><h2>Data</h2><a href='{base}data/latest.json'>data/latest.json</a><a href='{REPO_URL}#how-it-works'>Methodology</a><span>Source: Solana mainnet, Scope oracle</span></div>
 </div>
 <div class='disclaimer'><p><b>Independent, not affiliated with Kamino.</b> Computed from public on-chain data with an
 open method; figures can be wrong or out of date. Not financial advice.</p>{stamp}</div>
</div></footer>"""


def render(s: dict, refresh_s=None, site_url: str = DEFAULT_SITE_URL, versions=None) -> str:
    v = versions or {}
    site_url = site_url if site_url.endswith("/") else site_url + "/"
    m = s.get("market") or {}
    t = s.get("totals") or {}
    label = m.get("label") or "Main"
    addr = str(m.get("address") or "")
    title = f"{PRODUCT}: live Kamino Lend liquidation risk | {BRAND}"
    gen = e(s.get("generated_at") or "")
    intro = (f"<section class='intro' id='overview'><p class='eyebrow'><span class='pill'>Independent · not "
             f"affiliated with Kamino</span><span class='pill ghost'>Open source · MIT</span></p>"
             f"<h1>How close are Kamino Lend loans to liquidation?</h1>"
             f"<p class='lede'>Every borrowing position in the {e(label)} market, read straight from Solana and scored "
             f"with the protocol's own liquidation rule. This snapshot: <b>{money(t.get('debt_usd'))}</b> of debt "
             f"across <b>{count(t.get('loans'))}</b> loans.</p><dl class='meta'>"
             f"<div><dt>Market</dt><dd>{e(label)} · <a href='https://solscan.io/account/{e(addr)}' rel='noopener' "
             f"title='{e(addr)}'><code>{e(short_addr(addr))}</code></a></dd></div>"
             f"<div><dt>Snapshot</dt><dd><time datetime='{gen}'>{e(human_utc(s))}</time></dd></div>"
             f"<div><dt>Slot</dt><dd>{count(s.get('slot'))}</dd></div>"
             f"<div><dt>Prices</dt><dd>Scope oracle</dd></div></dl></section>")
    grid2 = bands_card(s) + loops_card(s)
    sections = [kpis(s), f"<div class='grid2'>{grid2}</div>" if grid2 else "", stress_card(s), pairs_card(s),
                positions_section(s), reserves_section(s), method_section(s), api_section(s, site_url)]
    blob = (json.dumps(s, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    script = f"assets/app.js?v={v['assets/app.js']}" if v.get("assets/app.js") else "assets/app.js"
    hjs = f"assets/health.js?v={v['assets/health.js']}" if v.get("assets/health.js") else "assets/health.js"
    poll = f" data-poll='{int(refresh_s)}'" if refresh_s else ""
    return (head(title, site_url, v, refresh_s=refresh_s) + f"\n<body{poll}>\n" + topbar(s) +
            "<div class='notice' id='notice' role='status' hidden><span>A newer snapshot is available.</span>"
            "<button type='button' class='btn' id='reload'>Reload</button></div>"
            f"<main id='main' class='wrap'>{intro}{''.join(sections)}</main>" + footer(s) +
            "<div class='tt' id='tt' role='tooltip' hidden></div>"
            f"<script type='application/json' id='snapshot'>{blob}</script>"
            f"<script src='{hjs}' defer></script><script src='{script}' defer></script>\n</body>\n</html>\n")


def render_404(site_url: str = DEFAULT_SITE_URL, versions=None) -> str:
    base = urlparse(site_url).path or "/"
    base = base if base.endswith("/") else base + "/"
    return (head(f"Page not found | {PRODUCT}", site_url, versions or {}, base=base, noindex=True) +
            "\n<body>\n" + topbar(None, base) +
            f"<main id='main' class='wrap nf'>{LOST}<p class='eyebrow'><span class='pill'>404 · Lost in space</span></p>"
            f"<h1>Nothing in the beam here</h1><p class='lede'>This page drifted out of range. The dashboard lives at "
            f"the site root.</p>"
            f"<p><a class='btn' href='{e(base)}'>Open the dashboard</a></p></main>" + footer(None, base) +
            "\n</body>\n</html>\n")
