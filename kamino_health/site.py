"""Write the static site: index.html, 404.html, the JSON API, static assets, robots.txt and sitemap.xml.

Output layout (OUT_DIR):
  index.html, 404.html          dashboard and not-found page
  snapshot.json                 latest snapshot (kept at the root for existing users)
  data/latest.json              latest snapshot, the documented public endpoint
  assets/, favicon.svg, ...     copied from kamino_health/web/
  robots.txt, sitemap.xml
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil

from .render_html import DEFAULT_SITE_URL, render, render_404

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def write_atomic(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def asset_versions() -> dict:
    """Short content hashes used as ?v= cache-busters for CSS/JS."""
    out = {}
    for rel in ("assets/app.css", "assets/app.js", "assets/health.js"):
        p = os.path.join(WEB_DIR, *rel.split("/"))
        if os.path.exists(p):
            with open(p, "rb") as f:
                out[rel] = hashlib.sha1(f.read()).hexdigest()[:10]
    return out


def copy_static(out_dir: str) -> None:
    if os.path.isdir(WEB_DIR):
        shutil.copytree(WEB_DIR, out_dir, dirs_exist_ok=True)


def write_site(out_dir: str, snap: dict, refresh_s=None, site_url: str | None = None, jupiter: dict | None = None) -> None:
    site_url = site_url or os.getenv("KH_SITE_URL") or DEFAULT_SITE_URL
    site_url = site_url if site_url.endswith("/") else site_url + "/"
    os.makedirs(out_dir, exist_ok=True)
    copy_static(out_dir)
    v = asset_versions()
    blob = json.dumps(snap, indent=1)
    write_atomic(os.path.join(out_dir, "snapshot.json"), blob)
    write_atomic(os.path.join(out_dir, "data", "latest.json"), blob)
    write_atomic(os.path.join(out_dir, "index.html"), render(snap, refresh_s, site_url, v))
    write_atomic(os.path.join(out_dir, "404.html"), render_404(site_url, v))
    if jupiter:   # prototype second protocol: <site>/jupiter/ and data/jupiter.json
        from .render_jupiter import render_jupiter
        write_atomic(os.path.join(out_dir, "data", "jupiter.json"), json.dumps(jupiter, indent=1))
        write_atomic(os.path.join(out_dir, "jupiter", "index.html"), render_jupiter(jupiter, site_url, v))
    write_atomic(os.path.join(out_dir, "robots.txt"), f"User-agent: *\nAllow: /\n\nSitemap: {site_url}sitemap.xml\n")
    lastmod = (snap.get("generated_at") or "")[:10]
    write_atomic(os.path.join(out_dir, "sitemap.xml"),
                 "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<urlset xmlns=\"http://www.sitemaps.org/schemas/sitemap/0.9\">"
                 f"<url><loc>{site_url}</loc>{f'<lastmod>{lastmod}</lastmod>' if lastmod else ''}"
                 "<changefreq>hourly</changefreq></url>"
                 + (f"<url><loc>{site_url}jupiter/</loc><changefreq>hourly</changefreq></url>" if jupiter else "")
                 + "</urlset>\n")
