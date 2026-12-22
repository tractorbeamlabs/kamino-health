"""Jupiter Lend page (prototype): same cards as the Kamino dashboard, rendered from a jupiter-lend-health/1 snapshot.

Published at <site>/jupiter/ with its JSON at <site>/data/jupiter.json.
"""
from __future__ import annotations

import json

from .render_html import (BRAND, REPO_URL, bands_card, card, count, e, footer, head, kpis, loops_card, money, num,
                          pairs_card, short_addr, simple_table, stress_card, topbar, human_utc)

PRODUCT_J = "Jupiter Lend Loan Health"
DESC_J = ("Prototype: open, independent view of Jupiter Lend liquidation risk on Solana, read from on-chain vault, "
          "tick and position accounts and scored with the protocol's own oracle price and liquidation threshold.")


def nav_j() -> str:
    return ("<nav class='nav' aria-label='Sections'><a href='../'>Kamino</a><a href='./' aria-current='page'>"
            "Jupiter Lend</a><a href='#stress'>Stress test</a><a href='#positions'>Positions</a>"
            "<a href='#vaults'>Vaults</a><a href='#method'>Method</a></nav>")


def badge_for(dn: float) -> str:
    if dn <= 0:
        return "<span class='badge crit'><span aria-hidden='true'>&#x2715;</span> Liquidatable</span>"
    if dn <= 2:
        return f"<span class='badge warn'><span aria-hidden='true'>!</span> {dn:.2f}%</span>"
    return f"<span class='plain'>{dn:.2f}%</span>"


def positions_j(s: dict) -> str:
    top = s.get("top_loans") or []
    if not top:
        return ""
    head_ = [("Position", False), ("Market · vault", False), ("Health", True), ("To line", True), ("Debt", True),
             ("Collateral", True), ("Collateral → debt", False)]
    rows = []
    for x in top:
        pa = str(x.get("position") or "")
        loop = " <span class='tag'>loop</span>" if x.get("correlated") else ""
        rows.append([
            (f"<a href='https://solscan.io/account/{e(pa)}' rel='noopener' target='_blank' title='{e(pa)}'>"
             f"<code>{e(short_addr(pa))}</code><span class='sr'> (opens Solscan)</span></a>", pa),
            (f"{e(x.get('market'))} · #{e(x.get('vault_id'))}", f"{x.get('market')}{num(x.get('vault_id')):05.0f}"),
            (f"{num(x.get('health')):.4f}", num(x.get("health"))),
            (badge_for(num(x.get("distance_pct"))), num(x.get("distance_pct"))),
            (money(x.get("debt_usd")), num(x.get("debt_usd"))),
            (money(x.get("collateral_usd")), num(x.get("collateral_usd"))),
            (f"{e(x.get('collateral'))} → {e(x.get('debt'))}{loop}", f"{x.get('collateral')}>{x.get('debt')}"),
        ])
    params = s.get("params") or {}
    return card("Riskiest positions",
                f"Positions with at least ${num(params.get('big_loan_usd', 1000)):,.0f} of debt within 10% of the "
                "line, closest first. Each links to its on-chain Position account.",
                f"<div class='scroll'>{simple_table(head_, rows, 'sortable positions')}</div>", "", "positions", "wide")


def vaults_j(s: dict) -> str:
    vs = sorted(s.get("vaults") or [], key=lambda v: -num(v.get("total_borrow_usd")))
    if not vs:
        return ""
    rows = []
    for v in vs:
        src = v.get("price_source") or ("no price: " + str(v.get("oracle_error") or "unsupported"))
        rows.append([
            (f"{e(v.get('market'))} · #{e(v.get('vault_id'))}", f"{v.get('market')}{num(v.get('vault_id')):05.0f}"),
            (f"<b>{e(v.get('collateral'))}</b> → {e(v.get('debt'))}", f"{v.get('collateral')}>{v.get('debt')}"),
            (money(v.get("total_borrow_usd")), num(v.get("total_borrow_usd"))),
            (money(v.get("positions_debt_usd")), num(v.get("positions_debt_usd"))),
            (f"{num(v.get('liquidation_threshold')) * 100:.1f}%", num(v.get("liquidation_threshold"))),
            (e(src), src),
        ])
    t = simple_table([("Vault", False), ("Collateral → debt", False), ("Vault borrow", True),
                      ("Sum of positions", True), ("Liq. threshold", True), ("Price used", False)], rows, "sortable")
    return (f"<section class='card wide' id='vaults' aria-labelledby='vaults-h'><details class='fold'>"
            f"<summary><span><h2 id='vaults-h'>Vaults, coverage and prices</h2><span class='card-sub'>{len(vs)} vaults "
            "with debt · 'Vault borrow' is the vault's own on-chain total; 'Sum of positions' is our per-position "
            "reconstruction (it runs higher where liquidated positions still show their pre-liquidation debt)</span>"
            f"</span></summary><div class='scroll'>{t}</div></details></section>")


def method_j(s: dict) -> str:
    t = s.get("totals") or {}
    aff = t.get("affected_by_liquidation") or {}
    return f"""
<section class='method' id='method' aria-labelledby='method-h'>
 <h2 class='sec-h' id='method-h'>How it works</h2>
 <div class='mgrid'>
  <article class='card step'><span class='stepn' aria-hidden='true'>1</span><h3>Read the chain</h3><p>Every
   VaultConfig, VaultState, Tick and borrow Position account of Jupiter Lend's Main and Ethena markets, read
   directly from Solana with a handful of <code>getProgramAccounts</code> calls.</p></article>
  <article class='card step'><span class='stepn' aria-hidden='true'>2</span><h3>Price like the protocol</h3><p>Each
   vault's oracle price comes from a <em>simulated</em> call of the oracle program's own
   <code>get_exchange_rate_liquidate</code> view (nothing is signed or sent). Where the oracle needs a freshly posted
   Pyth price, Jupiter's price API is used instead and the vault is flagged.</p></article>
  <article class='card step'><span class='stepn' aria-hidden='true'>3</span><h3>Score every position</h3><p
   class='formula'>health = 1.0015<sup>tick</sup> ÷ (oracle debt-per-collateral × liq. threshold)</p><p>The tick
   encodes the position's debt-to-collateral ratio; vault exchange prices convert raw amounts to tokens. A position
   is liquidatable at health ≥ 1.</p></article>
  <article class='card step'><span class='stepn' aria-hidden='true'>4</span><h3>Aggregate and stress</h3><p>Same
   bands, asset pairs and stress scenarios as the Kamino page, so the two protocols can be compared directly.</p>
   </article>
 </div>
 <div class='card limits'><h3>Prototype: limits</h3><ul>
  <li><b>Positions in liquidated ticks</b> ({count(aff.get('loans'))} positions) are excluded from the bands until the
   protocol's liquidation-branch history is replayed. Spot checks with Jupiter's SDK show such positions are fully or
   mostly liquidated already, so their remaining debt is far below the {money(aff.get('debt_usd_before'))} they held
   before liquidation.</li>
  <li><b>Smart (DEX-share) vaults</b> without a simple token price are listed but not scored yet.</li>
  <li>Vault exchange prices are the values stored at each vault's last update, so interest accrued since then is not
   included; USD values come from Jupiter's price API.</li>
  <li>The stress test is static, as on the Kamino page.</li>
 </ul><p class='fine'>Verification: the sum of per-position debt matches each vault's on-chain total borrow for vaults
 without liquidations, and on 2026-12-22 every sampled position outside a liquidated tick (8 of 8, across SOL, LST,
 BTC and stock-token vaults) matched Jupiter's official read SDK (<code>@jup-ag/lend-read</code>) to within 1e-10. Coverage this snapshot: {e(t.get('coverage_pct'))}% of vault borrow.</p></div>
</section>"""


def render_jupiter(s: dict, site_url: str, v: dict) -> str:
    site_url = site_url if site_url.endswith("/") else site_url + "/"
    t = s.get("totals") or {}
    title = f"{PRODUCT_J} (prototype) | {BRAND}"
    intro = (f"<section class='intro' id='overview'><p class='eyebrow'><span class='pill'>Prototype · independent, "
             f"not affiliated with Jupiter</span><span class='pill ghost'>Open source · MIT</span></p>"
             f"<h1>How close are Jupiter Lend loans to liquidation?</h1>"
             f"<p class='lede'>Every borrow position in Jupiter Lend's Main and Ethena markets, read straight from "
             f"Solana and scored with the protocol's own oracle price and liquidation threshold. This snapshot: "
             f"<b>{money(t.get('debt_usd'))}</b> of debt across <b>{count(t.get('loans'))}</b> positions "
             f"({money(t.get('vaults_total_borrow_usd'))} borrowed across all vaults).</p><dl class='meta'>"
             f"<div><dt>Snapshot</dt><dd><time datetime='{e(s.get('generated_at') or '')}'>{e(human_utc(s))}</time>"
             f"</dd></div><div><dt>Slot</dt><dd>{count(s.get('slot'))}</dd></div>"
             f"<div><dt>Coverage</dt><dd>{e(t.get('coverage_pct'))}% of vault borrow</dd></div>"
             f"<div><dt>Data</dt><dd><a href='../data/jupiter.json'>data/jupiter.json</a></dd></div></dl></section>")
    grid2 = bands_card(s) + loops_card(s)
    sections = [kpis(s), f"<div class='grid2'>{grid2}</div>" if grid2 else "", stress_card(s), pairs_card(s),
                positions_j(s), vaults_j(s), method_j(s)]
    top = topbar(s, "../")
    i, j = top.find("<nav"), top.find("</nav>")
    if i >= 0 and j > i:
        top = top[:i] + nav_j() + top[j + 6:]
    top = top.replace(f"<b>Kamino Loan Health</b>", f"<b>{PRODUCT_J}</b>")
    blob = json.dumps(s, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    js = f"../assets/app.js?v={v['assets/app.js']}" if v.get("assets/app.js") else "../assets/app.js"
    page = (head(title, site_url + "jupiter/", v, desc=DESC_J, base="../") + "\n<body>\n" + top +
            f"<main id='main' class='wrap'>{intro}{''.join(sections)}</main>" + footer(s, "../") +
            "<div class='tt' id='tt' role='tooltip' hidden></div>"
            f"<script type='application/json' id='snapshot'>{blob}</script>"
            f"<script src='{js}' defer></script>\n</body>\n</html>\n")
    return page.replace("Independent, not affiliated with Kamino.", "Independent, not affiliated with Kamino or Jupiter.")
