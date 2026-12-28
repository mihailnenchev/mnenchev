"""Daily stock prices (Yahoo Finance chart endpoint, unofficial, no key) and trade signals.

Signals are meant to be executed by hand at a broker without an API (e.g. Revolut).
"""
import json
import time
import urllib.parse
import urllib.request

from .strategy import signal

URL = "https://query1.finance.yahoo.com/v8/finance/chart/{}?range={}&interval=1d"


def parse_chart(payload, now=None):
    """Closed daily candles, oldest first, adjusted for splits and dividends. Returns (meta, candles)."""
    res = payload["chart"]["result"][0]
    meta, quote = res["meta"], res["indicators"]["quote"][0]
    adj = res["indicators"]["adjclose"][0]["adjclose"]
    candles = []
    for i, ts in enumerate(res.get("timestamp", [])):
        c = quote["close"][i]
        if c is None or adj[i] is None or quote["open"][i] is None:
            continue  # holiday / missing bar
        k = adj[i] / c
        candles.append({"start": ts * 1000, "open": quote["open"][i] * k, "high": quote["high"][i] * k,
                        "low": quote["low"][i] * k, "close": adj[i], "volume": quote["volume"][i] or 0})
    session = meta.get("currentTradingPeriod", {}).get("regular", {})
    now = time.time() if now is None else now
    if candles and session and candles[-1]["start"] / 1000 >= session["start"] and now < session["end"]:
        candles.pop()  # today's bar is still forming
    return meta, candles


def fetch_daily(symbol, range_="2y"):
    req = urllib.request.Request(URL.format(urllib.parse.quote(symbol), range_), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return parse_chart(json.load(resp))


def regime(closes, fast, slow):
    """(current signal, number of closed bars it has lasted). Age 1 = it flipped on the latest bar."""
    cur = signal(closes, fast, slow)
    if cur is None:
        return None, 0
    age = 1
    while len(closes) - age >= slow and signal(closes[: len(closes) - age], fast, slow) == cur:
        age += 1
    return cur, age


def action(sig, age):
    if sig == "buy":
        return "BUY" if age == 1 else "hold"
    if sig == "sell":
        return "SELL" if age == 1 else "stay out"
    return "no data"
