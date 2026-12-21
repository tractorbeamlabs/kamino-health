"""Plain-text (terminal) rendering of a snapshot. No dependencies."""
from __future__ import annotations


def usd(x: float) -> str:
    a = abs(x)
    if a >= 1e9:
        return f"${x / 1e9:.2f}B"
    if a >= 1e6:
        return f"${x / 1e6:.2f}M"
    if a >= 1e3:
        return f"${x / 1e3:.1f}k"
    return f"${x:,.0f}"


def render(s: dict, top: int = 10) -> str:
    t = s["totals"]
    L = []
    L.append(f"KAMINO LOAN HEALTH - {s['market']['label']}  ({s['generated_at']}, slot {s['slot']:,})")
    L.append(f"loans with debt >= ${s['params']['min_debt_usd']:,.0f}: {t['loans']:,}   debt {usd(t['debt_usd'])}   "
             f"collateral {usd(t['collateral_usd'])}")
    L.append(f"liquidatable now: {t['liquidatable_now']['loans']} loans, {usd(t['liquidatable_now']['debt_usd'])} debt   |   "
             f"underwater (debt > collateral): {t['underwater']['loans']} loans, shortfall {usd(t['underwater']['shortfall_usd'])}")
    L.append("")
    L.append("Debt near the liquidation line (cumulative, excluding loans already liquidatable)")
    for w in s["within"]:
        L.append(f"  within {w['within_pct']:>2}%   {w['loans']:>6,} loans   {usd(w['debt_usd']):>10} debt   "
                 f"(of which same-asset loops {usd(w.get('correlated_debt_usd', 0))})")
    L.append("")
    L.append(f"{'Distance band':18}{'loans':>8}{'debt':>12}{'collateral':>13}")
    for b in s["bands"]:
        L.append(f"{b['label']:18}{b['loans']:>8,}{usd(b['debt_usd']):>12}{usd(b['collateral_usd']):>13}")
    L.append("")
    st = s["stress"]
    L.append("Stress: debt that would be liquidatable if prices fell (" + st["note"] + ")")
    L.append(f"{'scenario':20}" + "".join(f"{'-' + str(x) + '%':>10}" for x in st["shocks_pct"]))
    for sc in st["scenarios"]:
        L.append(f"{sc['name']:20}" + "".join(f"{usd(r['debt_usd']):>10}" for r in sc["rows"]))
    L.append("")
    if s["by_pair"]:
        L.append(f"{'Pair (collateral -> debt)':30}{'loans':>7}{'debt':>11}{'liq now':>10}{'<2%':>10}{'<5%':>10}{'<10%':>10}")
        for p in s["by_pair"][:top]:
            L.append(f"{(p['collateral'] + ' -> ' + p['debt'] + (' *' if p.get('correlated') else ''))[:29]:30}{p['loans']:>7,}{usd(p['debt_usd']):>11}"
                     f"{usd(p['liquidatable_usd']):>10}{usd(p['within_2pct_usd']):>10}{usd(p['within_5pct_usd']):>10}"
                     f"{usd(p['within_10pct_usd']):>10}")
        L.append("  * same-asset loop: its distance moves with the exchange rate/peg between the two assets, not USD prices")
        L.append("")
    if s["top_loans"]:
        L.append(f"Closest loans with debt >= ${s['params']['big_loan_usd']:,.0f}")
        L.append(f"{'obligation':14}{'health':>8}{'to line':>9}{'debt':>10}{'LTV':>7}{'liq LTV':>8}  collateral -> debt")
        for x in s["top_loans"][:top]:
            L.append(f"{x['obligation'][:12] + '..':14}{x['health']:>8.4f}{x['distance_pct']:>8.2f}%{usd(x['debt_usd']):>10}"
                     f"{(x['ltv'] or 0) * 100:>6.1f}%{(x['liquidation_ltv'] or 0) * 100:>7.1f}%  "
                     f"{'+'.join(x['collateral_assets'])} -> {'+'.join(x['debt_assets'])}")
    return "\n".join(L)
