"""Public (no API key) market data from the Revolut X crypto exchange."""
import json
import time
import urllib.error
import urllib.request

BASE = "https://revx.revolut.com/api/1.0/public"
INTERVALS = (1, 5, 15, 30, 60, 240, 1440, 2880, 5760, 10080, 20160, 40320)  # minutes


def _get(path, key="data"):
    req = urllib.request.Request(f"{BASE}/{path}", headers={"Accept": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = json.load(resp)
                return body[key] if key else body
        except urllib.error.HTTPError as e:
            if e.code != 429 or attempt == 3:
                raise
            wait = e.headers.get("Retry-After", "")
            time.sleep(min(int(wait) if wait.isdigit() else 5 * (attempt + 1), 60))  # rate limited: back off


def fetch_candles(pair, interval):
    """Up to the last 1000 candles, oldest first. `start` is epoch milliseconds."""
    if interval not in INTERVALS:
        raise ValueError(f"interval must be one of {INTERVALS}")
    rows = _get(f"candles/{pair}?interval={interval}")
    return [
        {"start": r["start"], **{k: float(r[k]) for k in ("open", "high", "low", "close", "volume")}}
        for r in sorted(rows, key=lambda r: r["start"])
    ]


def fetch_best_bid_ask(pair):
    """(best bid, best ask) from the top of the order book."""
    book = _get(f"order-book/{pair}")
    return (max(float(b["p"]) for b in book["bids"]), min(float(a["p"]) for a in book["asks"]))


STABLE = {"USDC", "USDT", "DAI", "EURC", "PYUSD", "USDS", "FDUSD", "TUSD"}  # pegged coins are not investments


def fetch_pairs(quote="EUR"):
    """Active pairs quoted in `quote`, as 'BASE-QUOTE', stablecoins left out."""
    cfg = _get("configuration/pairs", key=None)
    return sorted(f"{v['base']}-{v['quote']}" for v in cfg.values()
                  if v["quote"] == quote and v.get("status") == "active" and v["base"] not in STABLE)
