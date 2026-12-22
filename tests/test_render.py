"""Offline tests for the static site: the dashboard renders from the sample snapshot and from sparse/partial
snapshots without crashing, and the site writer produces the public files."""
import json
import os
import tempfile
import unittest

from kamino_health.render_html import render, render_404
from kamino_health.site import write_site

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "..", "examples", "snapshot.sample.json")


class R(unittest.TestCase):
    def setUp(self):
        with open(SAMPLE, encoding="utf-8") as f:
            self.snap = json.load(f)

    def test_full_page(self):
        h = render(self.snap, 900)
        self.assertIn("<!DOCTYPE html>", h)
        self.assertIn("not affiliated with Kamino", h)
        self.assertIn("data/latest.json", h)
        self.assertIn("id='stress'", h)
        self.assertIn("og:image", h)
        self.assertIn("data-poll='900'", h)
        self.assertNotIn("<script>alert", h)

    def test_live_mode_hooks(self):
        """Live mode (app.js) finds the loans and prices it updates through data attributes; the method section
        explains it. Without a live section, none of it is rendered."""
        self.assertIn("live", self.snap)
        h = render(self.snap)
        self.assertIn("How live mode works", h)
        self.assertIn("assets/health.js", h)
        ob = self.snap["top_loans"][0]["obligation"]
        self.assertIn(f"data-ob='{ob}'", h)
        for k in ("health", "dist", "debt", "coll", "ltv", "liqltv"):
            self.assertIn(f"data-k='{k}'", h)
        self.assertIn(f"data-res='{self.snap['reserves'][0]['reserve']}'", h)
        self.assertEqual(set(self.snap["live"]["obligations"]),
                         {x["obligation"] for x in self.snap["top_loans"] + self.snap["biggest_near_line"]})
        s = {k: v for k, v in self.snap.items() if k != "live"}
        self.assertNotIn("How live mode works", render(s))

    def test_sparse_snapshots(self):
        for snap in ({}, {"schema": "kamino-health/1"},
                     {"totals": {"loans": 3}, "bands": [{"label": "0-1%"}], "within": [{"within_pct": 5}],
                      "stress": {"shocks_pct": [5], "scenarios": [{"name": "X", "rows": [{"drop_pct": 5}]}]},
                      "by_pair": [{"collateral": "A"}], "top_loans": [{"obligation": "abc"}],
                      "reserves": [{"symbol": "SOL"}]}):
            h = render(snap)
            self.assertIn("</html>", h)

    def test_escaping(self):
        s = dict(self.snap)
        s["market"] = {**s["market"], "label": "<script>alert(1)</script>"}
        self.assertNotIn("<script>alert(1)", render(s))

    def test_write_site(self):
        with tempfile.TemporaryDirectory() as d:
            write_site(d, self.snap, 900, "https://example.org/x/")
            for p in ("index.html", "404.html", "snapshot.json", "data/latest.json", "robots.txt", "sitemap.xml",
                      "site.webmanifest", "favicon.svg", "assets/app.css", "assets/app.js", "assets/health.js",
                      "assets/og.png"):
                self.assertTrue(os.path.exists(os.path.join(d, p)), p)
            with open(os.path.join(d, "data", "latest.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["schema"], self.snap["schema"])
            self.assertIn("href='/x/'", render_404("https://example.org/x/"))


if __name__ == "__main__":
    unittest.main()
