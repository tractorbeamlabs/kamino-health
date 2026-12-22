"""Command line entry point.

  python -m kamino_health snapshot            one snapshot -> static site in OUT_DIR (index.html, data/latest.json, ...), text to stdout
  python -m kamino_health loop --every 600    keep regenerating (minimum 60 s between runs)
  python -m kamino_health render FILE.json    re-render HTML/text (or --site DIR) from an existing snapshot (no RPC)
  python -m kamino_health validate            compare our health math with the program's own stored health
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time

from .health import MarketState
from .layout import MAIN_MARKET
from .render_html import render as render_html
from .render_text import render as render_text
from .rpc import Rpc, safe_host
from .site import write_site
from .snapshot import LIVE_RPC, build

PUBLIC_RPC = "https://api.mainnet-beta.solana.com"
log = logging.getLogger("kamino_health")


def load_dotenv(path: str = ".env") -> None:
    """Tiny .env reader (KEY=VALUE lines); real environment variables win."""
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


def config() -> dict:
    load_dotenv()
    return {
        "rpc_url": os.getenv("KAMINO_RPC_URL") or PUBLIC_RPC,
        "market": os.getenv("KAMINO_MARKET", MAIN_MARKET),
        "label": os.getenv("KAMINO_MARKET_LABEL", "Main"),
        "out_dir": os.getenv("KH_OUT_DIR", "data"),
        "min_debt": float(os.getenv("KH_MIN_DEBT_USD", "10")),
        "big_loan": float(os.getenv("KH_BIG_LOAN_USD", "1000")),
        # browser live mode: a CORS-enabled RPC without an API key (it is published in the page); "off" disables it
        "jupiter": os.getenv("KH_JUPITER", "on").lower() != "off",
        "live_rpc": None if os.getenv("KH_LIVE_RPC", "").lower() == "off" else (os.getenv("KH_LIVE_RPC") or LIVE_RPC),
    }


def write_atomic(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def run_once(cfg: dict, refresh_s: int | None, quiet: bool = False) -> dict:
    rpc = Rpc(cfg["rpc_url"])
    if cfg["rpc_url"] == PUBLIC_RPC:
        log.info("using the public RPC (set KAMINO_RPC_URL for a faster/more reliable provider)")
    else:
        log.info("using RPC host %s", safe_host(cfg["rpc_url"]))
    st = MarketState(rpc, cfg["market"])
    st.load()
    snap = build(st, cfg["label"], cfg["min_debt"], cfg["big_loan"], live_rpc=cfg["live_rpc"])
    jup = None
    if cfg["jupiter"]:   # prototype: Jupiter Lend page; a failure here never blocks the Kamino snapshot
        try:
            from . import jupiter
            jl = jupiter.JupiterLend(rpc)
            jl.load()
            jup = jupiter.build(jl, cfg["min_debt"], cfg["big_loan"])
        except Exception as ex:  # noqa: BLE001
            log.warning("jupiter lend snapshot failed: %s", str(ex)[:200])
    write_site(cfg["out_dir"], snap, refresh_s, jupiter=jup)
    if not quiet:
        print(render_text(snap))
    return snap


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="kamino_health", description="Kamino Lend loan-health snapshot (read-only)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("snapshot", help="take one snapshot")
    sp.add_argument("--refresh", type=int, default=None,
                    help="make the HTML page reload itself every N seconds (for hosted pages)")
    lp = sub.add_parser("loop", help="regenerate the snapshot periodically")
    lp.add_argument("--every", type=int, default=600, help="seconds between snapshots (min 60)")
    rp = sub.add_parser("render", help="render an existing snapshot JSON")
    rp.add_argument("file")
    rp.add_argument("--html", help="write HTML here")
    rp.add_argument("--site", help="write the whole static site (HTML, JSON API, assets) into this directory")
    vp = sub.add_parser("validate", help="cross-check our health against Kamino's public API")
    vp.add_argument("--n", type=int, default=20, help="number of loans to compare")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    cfg = config()

    if a.cmd == "snapshot":
        run_once(cfg, a.refresh)
    elif a.cmd == "loop":
        every = max(60, a.every)
        while True:
            t0 = time.time()
            try:
                run_once(cfg, every, quiet=True)
                log.info("snapshot written to %s", cfg["out_dir"])
            except Exception as ex:  # keep the loop alive across RPC hiccups
                log.warning("snapshot failed: %s", str(ex)[:200])
            time.sleep(max(5, every - (time.time() - t0)))
    elif a.cmd == "render":
        snap = json.load(open(a.file, encoding="utf-8"))
        if a.html:
            write_atomic(a.html, render_html(snap))
        if a.site:
            write_site(a.site, snap)
        print(render_text(snap))
    elif a.cmd == "validate":
        from .validate import run as validate_run
        st = MarketState(Rpc(cfg["rpc_url"]), cfg["market"])
        st.load()
        rows = validate_run(st, a.n)
        print(f"{'obligation':14}{'ours':>9}{'kamino':>9}{'diff':>9}{'debt ours':>13}{'debt kamino':>13}  note")
        ok = []
        for r in rows:
            if "error" in r:
                print(f"{r['obligation'][:12]:14} error: {r['error']}")
                continue
            note = "position changed since Kamino's data point" if r["position_changed"] else ""
            if r["diff"] is not None and not r["position_changed"]:
                ok.append(abs(r["diff"]))
            print(f"{r['obligation'][:12]:14}{r['ours']:>9.4f}{(r['kamino'] or 0):>9.4f}{(r['diff'] or 0):>+9.4f}"
                  f"{r['debt_ours']:>13,}{(r['debt_kamino'] or 0):>13,}  {note}")
        if ok:
            ok.sort()
            print(f"\ncomparable loans: {len(ok)}  median |diff| {ok[len(ok) // 2]:.5f}  max |diff| {ok[-1]:.5f} "
                  f"(Kamino data point: {rows[0].get('kamino_ts')})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
