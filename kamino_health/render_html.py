"""Single self-contained HTML page (no external assets, no JavaScript needed) rendered from a snapshot dict.
The snapshot itself is embedded as <script type="application/json" id="snapshot"> for anyone scraping the page."""
from __future__ import annotations

import html
import json

from .render_text import usd

# Sequential blue ramp (light -> dark) for magnitude; one hue only.
RAMP = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]

CSS = """
.viz-root{color-scheme:light;--surface-1:#fff;--surface-2:#f6f7f9;--text-primary:#191919;--text-secondary:#666;
--grid:#e4e6ea;--bar:#257de0;--critical:#d03b3b;--warning:#b86e00}
@media (prefers-color-scheme:dark){.viz-root{color-scheme:dark;--surface-1:#191919;--surface-2:#222;--text-primary:#efefef;
--text-secondary:#9c9c9c;--grid:#333;--bar:#338ced;--critical:#eb6263;--warning:#e0a030}}
*{box-sizing:border-box}body{margin:0}
.viz-root{background:var(--surface-1);color:var(--text-primary);font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
padding:24px;max-width:1180px;margin:0 auto}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:28px 0 8px}
.sub{color:var(--text-secondary);font-size:13px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin-top:18px}
.tile{background:var(--surface-2);border-radius:8px;padding:12px 14px}
.tile .k{color:var(--text-secondary);font-size:12px;text-transform:uppercase;letter-spacing:.04em}
.tile .v{font-size:24px;font-weight:600;margin-top:2px;font-variant-numeric:tabular-nums}
.tile .n{color:var(--text-secondary);font-size:12px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:6px 8px;border-bottom:1px solid var(--grid);text-align:right;white-space:nowrap}
th{color:var(--text-secondary);font-weight:500;font-size:12px}
th:first-child,td:first-child{text-align:left}
td.l{text-align:left}
.barcell{width:45%}.bar{height:14px;background:var(--bar);border-radius:0 4px 4px 0;min-width:2px}
.heat td.h{color:#0b0b0b}.heat td.h.dark{color:#fff}
.crit{color:var(--critical);font-weight:600}.warn{color:var(--warning);font-weight:600}
a{color:inherit}code{font-size:12px}
.wrap{overflow-x:auto}
.foot{margin-top:28px;color:var(--text-secondary);font-size:12px}
"""


def e(x) -> str:
    return html.escape(str(x))


def heat(v: float, vmax: float) -> tuple[str, bool]:
    if vmax <= 0 or v <= 0:
        return "transparent", False
    i = min(len(RAMP) - 1, int(v / vmax * (len(RAMP) - 1) + 0.5))
    return RAMP[i], i >= 3


def render(s: dict, refresh_s: int | None = None) -> str:
    t = s["totals"]
    m = s["market"]
    out = ["<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>",
           "<meta name='viewport' content='width=device-width,initial-scale=1'>",
           f"<title>Kamino loan health - {e(m['label'])}</title>"]
    if refresh_s:
        out.append(f"<meta http-equiv='refresh' content='{int(refresh_s)}'>")
    out.append(f"<style>{CSS}</style></head><body><main class='viz-root'>")
    out.append(f"<h1>Kamino loan health: how close are loans to liquidation?</h1>")
    out.append(f"<div class='sub'>{e(m['label'])} market <code>{e(m['address'])}</code> · snapshot {e(s['generated_at'])} "
               f"(slot {s['slot']:,}) · prices: Scope oracle · read-only, open source</div>")

    # ---- headline tiles
    w = {x["within_pct"]: x for x in s["within"]}
    tiles = [
        ("Loans with debt", f"{t['loans']:,}", f"debt ≥ ${s['params']['min_debt_usd']:,.0f}"),
        ("Total debt", usd(t["debt_usd"]), f"collateral {usd(t['collateral_usd'])}"),
        ("Liquidatable now", usd(t["liquidatable_now"]["debt_usd"]), f"{t['liquidatable_now']['loans']} loans"),
        ("Within 2% of line", usd(w[2]["debt_usd"]), f"{w[2]['loans']:,} loans · loops {usd(w[2].get('correlated_debt_usd', 0))}"),
        ("Within 10% of line", usd(w[10]["debt_usd"]), f"{w[10]['loans']:,} loans · loops {usd(w[10].get('correlated_debt_usd', 0))}"),
        ("Underwater", usd(t["underwater"]["shortfall_usd"]), f"shortfall on {t['underwater']['loans']} loans"),
    ]
    out.append("<div class='tiles'>")
    for k, v, n in tiles:
        out.append(f"<div class='tile'><div class='k'>{e(k)}</div><div class='v'>{e(v)}</div><div class='n'>{e(n)}</div></div>")
    out.append("</div>")

    # ---- distance bands (single series bar: no legend; numbers in the table)
    out.append("<h2>Debt by distance to the liquidation line</h2><div class='sub'>Distance = 1 − health. For a loan with "
               "stablecoin debt it is the collateral price drop that makes it liquidatable.</div><div class='wrap'><table>")
    out.append("<tr><th>Distance</th><th>Loans</th><th>Debt</th><th>Collateral</th><th class='barcell'></th></tr>")
    bmax = max((b["debt_usd"] for b in s["bands"]), default=0) or 1
    for b in s["bands"]:
        pct = 100 * b["debt_usd"] / bmax
        tip = f"{b['label']}: {b['loans']:,} loans, {usd(b['debt_usd'])} debt"
        bar = f"<div class='bar' style='width:{min(pct, 100):.1f}%' title='{e(tip)}'></div>" if pct else ""
        cls = " class='crit'" if b["label"] == "liquidatable now" and b["loans"] else ""
        out.append(f"<tr title='{e(tip)}'><td{cls}>{e(b['label'])}</td><td>{b['loans']:,}</td><td>{usd(b['debt_usd'])}</td>"
                   f"<td>{usd(b['collateral_usd'])}</td><td class='l barcell'>{bar}</td></tr>")
    out.append("</table></div>")

    # ---- stress table (heat by debt, one hue)
    st = s["stress"]
    out.append(f"<h2>Stress test: debt that would be liquidatable after a price drop</h2><div class='sub'>{e(st['note'])}. "
               "Cells: total liquidatable debt (in brackets: newly liquidatable loans).</div><div class='wrap'><table class='heat'>")
    out.append("<tr><th>Price falls</th>" + "".join(f"<th>−{x}%</th>" for x in st["shocks_pct"]) + "</tr>")
    vmax = max((r["debt_usd"] for sc in st["scenarios"] for r in sc["rows"]), default=0)
    for sc in st["scenarios"]:
        cells = []
        for r in sc["rows"]:
            bg, dark = heat(r["debt_usd"], vmax)
            tip = f"{sc['name']} −{r['drop_pct']}%: {usd(r['debt_usd'])} liquidatable ({r['loans']:,} loans; " \
                  f"{r['new_loans']:,} newly, {usd(r['new_debt_usd'])})"
            cells.append(f"<td class='h{' dark' if dark else ''}' style='background:{bg}' title='{e(tip)}'>"
                         f"{usd(r['debt_usd'])}<br><span style='font-size:11px'>({r['new_loans']:,})</span></td>")
        out.append(f"<tr><td>{e(sc['name'])}</td>{''.join(cells)}</tr>")
    out.append("</table></div>")

    # ---- pairs
    if s["by_pair"]:
        out.append("<h2>At-risk debt by asset pair</h2><div class='sub'>Pair = each loan's largest collateral asset → "
                   "largest debt asset. Sorted by debt within 10% of the line. <b>loop</b> = same-asset loan (e.g. an LST borrowing SOL, a stablecoin borrowing a stablecoin): its distance moves with the exchange rate or peg between the two assets, not with USD prices.</div><div class='wrap'><table>")
        out.append("<tr><th>Collateral → debt</th><th>Loans</th><th>Total debt</th><th>Liquidatable</th><th>&lt; 2%</th>"
                   "<th>&lt; 5%</th><th>&lt; 10%</th></tr>")
        for p in s["by_pair"]:
            out.append(f"<tr><td>{e(p['collateral'])} → {e(p['debt'])}{' <span class=sub>loop</span>' if p.get('correlated') else ''}</td><td>{p['loans']:,}</td><td>{usd(p['debt_usd'])}</td>"
                       f"<td>{usd(p['liquidatable_usd'])}</td><td>{usd(p['within_2pct_usd'])}</td>"
                       f"<td>{usd(p['within_5pct_usd'])}</td><td>{usd(p['within_10pct_usd'])}</td></tr>")
        out.append("</table></div>")

    # ---- loans
    def loan_table(rows, title, sub):
        if not rows:
            return
        out.append(f"<h2>{e(title)}</h2><div class='sub'>{e(sub)}</div><div class='wrap'><table>")
        out.append("<tr><th>Obligation</th><th>Health</th><th>To line</th><th>Debt</th><th>LTV</th><th>Liq. LTV</th>"
                   "<th style='text-align:left'>Collateral → debt</th></tr>")
        for x in rows:
            d = x["distance_pct"]
            cls = "crit" if d <= 0 else "warn" if d <= 2 else ""
            ltv = f"{x['ltv'] * 100:.1f}%" if x.get("ltv") is not None else "-"
            lltv = f"{x['liquidation_ltv'] * 100:.1f}%" if x.get("liquidation_ltv") is not None else "-"
            hl = f"{x['health']:.4f}" if "health" in x else "-"
            out.append(f"<tr><td><a href='https://solscan.io/account/{e(x['obligation'])}' rel='noopener'>"
                       f"<code>{e(x['obligation'][:6])}…{e(x['obligation'][-4:])}</code></a></td><td>{hl}</td>"
                       f"<td class='{cls}'>{'LIQUIDATABLE' if d <= 0 else f'{d:.2f}%'}</td><td>{usd(x['debt_usd'])}</td>"
                       f"<td>{ltv}</td><td>{lltv}</td><td class='l'>{e('+'.join(x['collateral_assets']))} → "
                       f"{e('+'.join(x['debt_assets']))}</td></tr>")
        out.append("</table></div>")

    loan_table(s["top_loans"], "Closest loans to liquidation",
               f"Loans with at least ${s['params']['big_loan_usd']:,.0f} of debt within 10% of the line, closest first.")
    big = [{**x, "ltv": None, "liquidation_ltv": None} for x in s.get("biggest_near_line", [])]
    loan_table(big, "Biggest loans within 5% of the line", "Largest debt first.")

    # ---- prices
    out.append("<h2>Prices used</h2><div class='wrap'><table><tr><th>Asset</th><th>Family</th><th>Price</th><th>Source</th>"
               "<th>Oracle age</th><th>Liq. threshold</th><th>Borrow factor</th></tr>")
    for r in s["reserves"]:
        p = r["price_usd"] or 0
        age = r["price_age_s"]
        out.append(f"<tr><td>{e(r['symbol'])}</td><td>{e(r['family'])}</td><td>{p:,.6g}</td><td>{e(r['price_source'])}</td>"
                   f"<td>{'-' if age is None else (str(age) + 's' if age < 3600 else f'{age / 3600:.1f}h')}</td>"
                   f"<td>{r['liquidation_threshold'] * 100:.0f}%</td><td>{r['borrow_factor']:.2f}</td></tr>")
    out.append("</table></div>")

    out.append("<div class='foot'>Health = borrow-factor-adjusted debt ÷ Σ(collateral × liquidation threshold); a loan is "
               "liquidatable at 1.0. Elevation-group loans use the group's threshold and a borrow factor of 1. Computed "
               "independently from on-chain accounts; not affiliated with Kamino. Not financial advice. "
               "Machine-readable snapshot: <code>snapshot.json</code> (schema <code>" + e(s["schema"]) + "</code>). "
               "Built by Tractor Beam Labs.</div>")
    blob = json.dumps(s, separators=(",", ":")).replace("</", "<\\/")
    out.append(f"<script type='application/json' id='snapshot'>{blob}</script></main></body></html>")
    return "\n".join(out)
