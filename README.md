# kamino-health

**How close are Kamino loans to liquidation?** An open-source, read-only tool that reads every borrowing position
(obligation) in a [Kamino Lend](https://kamino.finance) market straight from Solana, computes each loan's health with
the program's own rules, and publishes:

- **debt near the liquidation line** by distance band (liquidatable now, within 1%, 2%, 5%, 10%, ...)
- **at-risk debt by asset pair** (e.g. JitoSOL -> SOL, SOL -> USDC), with same-asset "loops" flagged
- **the closest and the biggest at-risk loans** (linked to Solscan)
- **a stress table**: how much debt becomes liquidatable if SOL / BTC / ETH fall 5-50%, or if SOL liquid-staking
  tokens lose value against SOL
- the **prices** used (Scope oracle, with age) and each asset's liquidation threshold / borrow factor

Output is a small JSON snapshot (stable schema, below) and a static dashboard site (server-rendered HTML with
charts, light/dark themes and a JSON API; a small vanilla JS file adds tooltips, sorting and filtering, but every
number is in the HTML), plus a plain-text terminal view. No framework, no build step, no CDN.

## Why it matters

Kamino is one of the largest lending markets on Solana (the main market alone holds ~$250M of debt across ~20,000
loans with debt >= $10 at the time of writing). Its liquidation risk is public data, but today it is only visible to
teams that run their own indexers. A free, transparent, reproducible view helps:

- **Borrowers**: see how crowded their position type is and how a market move would cascade.
- **Risk teams and curators** (Kamino, LST issuers, stablecoin issuers, DAOs): see concentration — e.g. on
  2026-12-21, **$69M of the $70M within 5% of the line was LST->SOL loops**, which a SOL price crash barely affects
  but which are sensitive to the LST/SOL rate and to SOL borrow rates exceeding staking yield.
- **Liquidators and keepers**: size the opportunity and the capacity needed in a crash (SOL -30% => ~$32M of debt
  becomes liquidatable in the main market today).
- **Researchers / journalists**: a citable, scriptable snapshot format with a documented method.

## Quick start

Requirements: Python 3.9+. No third-party packages are required. Installing `zstandard` is recommended (the RPC then
sends compressed account data: ~10x less bandwidth).

```bash
git clone https://github.com/tractorbeamlabs/kamino-health && cd kamino-health
cp config.example.env .env          # then edit: set KAMINO_RPC_URL to your RPC provider (optional)
pip install zstandard               # optional, recommended
python -m kamino_health snapshot    # -> static site in data/ (index.html, data/latest.json, ...), text on stdout
```

Other commands:

```bash
python -m kamino_health loop --every 600         # regenerate every 10 min (min 60 s); page auto-refreshes
python -m kamino_health render data/snapshot.json --site out/     # re-render the whole site, no RPC
python -m kamino_health validate --n 20          # cross-check health against Kamino's public API
python -m unittest discover -s tests             # offline tests
```

Serve `data/` with any static web server (nginx, Cloudflare Pages, S3...).

**Live dashboard:** https://tractorbeamlabs.github.io/kamino-health/ (JSON API: [`data/latest.json`](https://tractorbeamlabs.github.io/kamino-health/data/latest.json); the same file is also served at `snapshot.json` for older links). It is rebuilt about every 15 minutes by the GitHub Actions workflow in [`.github/workflows/dashboard.yml`](.github/workflows/dashboard.yml), which runs the tests, takes a snapshot and publishes it to GitHub Pages. To run your own copy, fork the repo, set Pages to "GitHub Actions" and optionally add a `KAMINO_RPC_URL` repository secret.

### Configuration (environment variables or `.env`)

| Variable | Default | Meaning |
|---|---|---|
| `KAMINO_RPC_URL` | `https://api.mainnet-beta.solana.com` | Solana RPC endpoint. Keys in the URL are never logged. |
| `KAMINO_MARKET` | `7u3HeHxYDLhnCoErrtycNokbQYbWGzLs6JSDqGAv5PfF` | Lending market (Main). Other Kamino markets work too. |
| `KAMINO_MARKET_LABEL` | `Main` | Name shown on the page. |
| `KH_OUT_DIR` | `data` | Where the static site (`index.html`, `data/latest.json`, `snapshot.json`, assets) is written. |
| `KH_SITE_URL` | `https://tractorbeamlabs.github.io/kamino-health/` | Public URL of the site (canonical link, social cards, sitemap). |
| `KH_MIN_DEBT_USD` | `10` | Loans with less debt are counted separately as dust. |
| `KH_BIG_LOAN_USD` | `1000` | Minimum debt for the "closest loans" table. |

**RPC load**: one snapshot = 5 RPC calls (market, reserves, oracle accounts, all obligations with debt via one
filtered `getProgramAccounts` with a data slice, slot). It took ~4 s on the public endpoint. Public endpoints may
rate-limit or refuse `getProgramAccounts`; the client backs off and retries, but for a public deployment use a
provider that allows `getProgramAccounts` and keep the interval >= 5 min.

## How it works

```
Solana RPC ──► rpc.py (JSON-RPC, retry/back-off, base64/zstd)
               │
               ▼
            layout.py   byte layouts: LendingMarket, Reserve, Obligation, Scope OraclePrices
               │
               ▼
            health.py   prices (Scope chain per reserve), interest accrual, health per loan, asset families
               │
               ▼
            snapshot.py bands, pairs, top loans, stress table  ──►  snapshot.json
               │
               ├──► render_html.py + site.py  index.html, 404.html, data/latest.json, assets (kamino_health/web/)
               └──► render_text.py  terminal summary
```

**Health** follows Kamino's liquidation rule:

```
health = Σ debt_i × price_i × borrow_factor_i   /   Σ collateral_j × price_j × liquidation_threshold_j
```

A loan is liquidatable at `health >= 1`. **Distance** = `1 - health`: how much the liquidation-weighted collateral can
shrink (or adjusted debt grow) before liquidation. For a loan with stablecoin debt it equals the collateral price drop
that triggers liquidation.

- Collateral is held as cTokens; it is converted with the reserve's current exchange rate
  (`(available + borrowed - fees) / cToken supply`).
- Debt is accrued to now with the reserve's cumulative borrow rate divided by the rate stored on the loan.
- Loans in an **elevation group** use the group's liquidation threshold and a borrow factor of 1.
- **Prices** come from the Scope oracle entries configured on each reserve (product of its price chain, e.g.
  JitoSOL/SOL x SOL/USD), read at the same moment as the loans. If a reserve has no Scope configuration, the price
  stored on the reserve at its last refresh is used.

**Stress test**: each loan's collateral and debt are split by asset family (SOL, LST, BTC, ETH, STABLE, OTHER).
A scenario multiplies the chosen families' prices and recomputes every loan's health; the table shows total debt
(at stressed prices) of loans at `health >= 1` and how many of them are newly liquidatable.

## Snapshot format (`kamino-health/1`)

```jsonc
{
  "schema": "kamino-health/1",
  "generated_at": "2026-12-21T19:54:32Z", "ts": 1797882872, "slot": 484324470,
  "market": {"address": "...", "label": "Main", "program": "KLend2g3..."},
  "params": {"min_debt_usd": 10, "big_loan_usd": 1000, "distance": "..."},
  "totals": {"loans": 20634, "loans_below_min_debt": 29421, "debt_usd": ..., "collateral_usd": ...,
             "liquidatable_now": {"loans": 0, "debt_usd": 0}, "underwater": {"loans": 0, "debt_usd": 0, "shortfall_usd": 0}},
  "bands":  [{"label": "0-1%", "min_distance": 0.0, "max_distance": 0.01, "loans": 54, "debt_usd": ..., "collateral_usd": ...}, ...],
  "within": [{"within_pct": 5, "loans": 846, "debt_usd": ..., "correlated_debt_usd": ..., "collateral_usd": ...}, ...],
  "by_pair": [{"collateral": "JITOSOL", "debt": "SOL", "correlated": true, "loans": 979, "debt_usd": ...,
               "liquidatable_usd": 0, "within_2pct_usd": 0, "within_5pct_usd": ..., "within_10pct_usd": ...}, ...],
  "top_loans": [{"obligation": "...", "health": 0.998, "distance_pct": 0.2, "debt_usd": ..., "collateral_usd": ...,
                 "ltv": 0.918, "liquidation_ltv": 0.92, "collateral_assets": ["USDT"], "debt_assets": ["USDC"],
                 "elevation_group": 1, "correlated": true}, ...],
  "biggest_near_line": [...],
  "stress": {"shocks_pct": [5, 10, 15, 20, 30, 40, 50], "note": "...",
             "scenarios": [{"name": "SOL (incl. LSTs)", "families": ["SOL", "LST"],
                            "rows": [{"drop_pct": 5, "loans": ..., "debt_usd": ..., "new_loans": ..., "new_debt_usd": ...}, ...]}, ...]},
  "reserves": [{"reserve": "...", "symbol": "SOL", "family": "SOL", "price_usd": 57.3, "price_source": "scope",
                "price_age_s": 4, "liquidation_threshold": 0.8, "borrow_factor": 1.0}, ...]
}
```

USD amounts are floats rounded to cents. Fields may be added in later `/1` snapshots; renames bump the version.
A real example is in [`examples/snapshot.sample.json`](examples/snapshot.sample.json) and the page it renders in
[`examples/dashboard.sample.html`](examples/dashboard.sample.html).

## Verification

- `python -m kamino_health validate` compares our health with Kamino's own public API
  (`api.kamino.finance/.../obligations/<id>/metrics/history`, refreshed stats). On 2026-12-21, for the 10 largest and
  10 closest-to-liquidation loans: 19 comparable loans, **median |diff| 0.00002, max 0.0029** (the max is a
  SOL-collateral loan whose price moved since Kamino's daily 00:00 data point; one loan was skipped because its debt
  changed since then).
- An independent liquidation monitor using the same byte layouts agreed on the 25 loans closest to the line
  to 5 decimal places at the same moment.
- Offline unit tests build synthetic accounts from the documented layout and check decoding, interest accrual,
  elevation groups and the stress math.

## Approximations and limits

- **Asset pair** = each loan's largest collateral asset -> largest debt asset; multi-asset loans are attributed to
  their main pair. "Same-asset loop" uses the same main-asset classification.
- **Asset families** are assigned from reserve symbols (`*SOL` and INF => LST; `*BTC` => BTC; `*ETH` => ETH; a list of
  stablecoins). New listings with unusual symbols fall into OTHER (not shocked) until the list is updated.
- **Stress test** is static: it applies the shock instantly and does not model liquidations themselves (which reduce
  debt), cascading price impact, borrower top-ups, interest, or oracle behaviour during a crash. One family moves at a
  time (plus the combined row); correlations between families are not modelled.
- **LST depeg row**: Kamino prices many LSTs from the stake pool's exchange rate through Scope, so a secondary-market
  discount does not by itself move these loans; the row shows sensitivity to the LST/SOL price Kamino uses.
- **Oracle staleness**: we use the Scope price currently stored on chain. Kamino rejects prices older than each
  reserve's max age at liquidation time and some Scope entries are derived (refreshed on demand), so a stored entry can
  lag its source by tens of seconds. The page shows the age of every price.
- Not modelled: Kamino's auto-deleverage / soft-liquidation features, per-reserve deposit/borrow limits, obligation
  orders, and the liquidation bonus / close factor (they affect what a liquidation pays, not whether it is possible).
- Snapshot only: loans are read at one moment; nothing is stored between runs.

## Safety

Read-only: the tool never signs or sends transactions and needs no wallet. RPC URLs (which often contain API keys) are
never printed; errors show only the host. `.env` and generated data are git-ignored.

## License

MIT, see [LICENSE](LICENSE). Not affiliated with Kamino. Nothing here is financial advice.
Built by Tractor Beam Labs.
