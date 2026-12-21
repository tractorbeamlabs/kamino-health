"""Minimal Solana JSON-RPC client (stdlib only) with retry/back-off, plus base58 helpers.

The RPC URL often embeds an API key, so it is never logged: errors show only the host.
"""
from __future__ import annotations

import base64
import gzip
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

try:  # optional: lets us ask the RPC for zstd-compressed account data (~5-10x less bandwidth)
    import zstandard as _zstd
except ImportError:  # pragma: no cover - plain base64 works everywhere
    _zstd = None

log = logging.getLogger("kamino_health.rpc")

_B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_B58_IDX = {c: i for i, c in enumerate(_B58)}


def b58encode(b: bytes) -> str:
    n = int.from_bytes(b, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _B58[r] + out
    pad = len(b) - len(b.lstrip(b"\0"))
    return "1" * pad + out


def b58decode(s: str) -> bytes:
    n = 0
    for c in s:
        n = n * 58 + _B58_IDX[c]
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(s) - len(s.lstrip("1"))
    return b"\0" * pad + body


def safe_host(url: str) -> str:
    """Host only - never the path/query, which may hold an API key."""
    try:
        return urllib.parse.urlsplit(url).hostname or "rpc"
    except ValueError:
        return "rpc"


class RpcError(RuntimeError):
    pass


class Rpc:
    def __init__(self, url: str, timeout: float = 180, retries: int = 5, min_interval: float = 0.25):
        self.url = url
        self.host = safe_host(url)
        self.timeout = timeout
        self.retries = retries
        self.min_interval = min_interval  # be polite to (rate-limited) public RPCs
        self._last = 0.0
        self.calls = 0
        self.encoding = "base64+zstd" if _zstd else "base64"

    def call(self, method: str, params: list):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
        delay = 2.0
        for attempt in range(1, self.retries + 1):
            wait = self.min_interval - (time.time() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.time()
            self.calls += 1
            req = urllib.request.Request(self.url, data=body, headers={
                "Content-Type": "application/json", "Accept-Encoding": "gzip", "User-Agent": "kamino-health/0.1"})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    raw = r.read()
                    if r.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                j = json.loads(raw)
                if "error" in j:
                    err = j["error"]
                    # -32005/-32429 style errors and "too many requests" are worth retrying; others are not
                    msg = str(err.get("message", err))[:200] if isinstance(err, dict) else str(err)[:200]
                    if attempt < self.retries and any(k in msg.lower() for k in ("rate", "too many", "timeout", "busy")):
                        log.warning("%s %s: %s - retry %d in %.0fs", self.host, method, msg, attempt, delay)
                    else:
                        raise RpcError(f"{method}: {msg}")
                else:
                    return j["result"]
            except urllib.error.HTTPError as e:
                log.warning("%s %s: HTTP %s - retry %d in %.0fs", self.host, method, e.code, attempt, delay)
            except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as e:
                log.warning("%s %s: %s - retry %d in %.0fs", self.host, method, type(e).__name__, attempt, delay)
            if attempt == self.retries:
                break
            time.sleep(delay)
            delay = min(delay * 2, 60)
        raise RpcError(f"{method} failed after {self.retries} attempts on {self.host}")

    # ------------------------------------------------------------------ helpers
    def decode(self, data) -> bytes:
        """Account data as returned with self.encoding -> raw bytes."""
        b64, enc = data[0], data[1]
        raw = base64.b64decode(b64)
        if enc == "base64+zstd":
            return _zstd.ZstdDecompressor().decompress(raw, max_output_size=1 << 20)
        return raw

    def get_multiple(self, keys: list[str], data_slice: dict | None = None, batch: int = 100) -> dict[str, bytes]:
        """getMultipleAccounts in batches of 100 (the RPC maximum). Missing accounts are omitted."""
        out: dict[str, bytes] = {}
        for i in range(0, len(keys), batch):
            cfg = {"encoding": self.encoding, "commitment": "confirmed"}
            if data_slice:
                cfg["dataSlice"] = data_slice
            res = self.call("getMultipleAccounts", [keys[i:i + batch], cfg])
            for k, a in zip(keys[i:i + batch], res["value"]):
                if a:
                    out[k] = self.decode(a["data"])
        return out

    def get_program_accounts(self, program: str, filters: list, data_slice: dict | None = None) -> list[tuple[str, bytes]]:
        cfg = {"encoding": self.encoding, "commitment": "confirmed", "filters": filters}
        if data_slice:
            cfg["dataSlice"] = data_slice
        res = self.call("getProgramAccounts", [program, cfg])
        return [(a["pubkey"], self.decode(a["account"]["data"])) for a in res]
