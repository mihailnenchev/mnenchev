"""Market scanner: rank a stock universe by momentum, keep only confirmed uptrends."""
import csv
import io
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from .stocks import action, fetch_daily, regime
from .strategy import sma

SP500_CSV = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
M1, M3, M6, LONG = 21, 63, 126, 200  # trading days


def sp500():
    """[(yahoo ticker, name, sector)] from a community-maintained list of S&P 500 members."""
    with urllib.request.urlopen(SP500_CSV, timeout=20) as resp:
        rows = csv.DictReader(io.StringIO(resp.read().decode()))
        return [(r["Symbol"].replace(".", "-"), r["Security"], r["GICS Sector"]) for r in rows]


def analyse(closes, fast, slow):
    """Momentum and trend facts for one stock, or None if history is too short."""
    if len(closes) <= max(LONG, M6):
        return None
    ret = lambda n: closes[-1] / closes[-1 - n] - 1
    sig, age = regime(closes, fast, slow)
    return {
        "close": closes[-1], "r1": ret(M1), "r3": ret(M3), "r6": ret(M6),
        "above_long": closes[-1] > sma(closes, LONG), "signal": sig, "age": age, "action": action(sig, age),
    }


def scan(universe, fast=20, slow=50, live=False, workers=8):
    """Returns (rows sorted by 6-month return, failed symbols). Every row carries `uptrend`."""
    def one(item):
        sym, name, sector = item
        try:
            a = analyse([c["close"] for c in fetch_daily(sym, "2y", live)[1]], fast, slow)
        except Exception as e:  # one bad ticker must not stop the scan
            return sym, e
        if a is None:
            return sym, "short history"
        a.update(symbol=sym, name=name, sector=sector, uptrend=a["above_long"] and a["signal"] == "buy")
        return sym, a

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(one, universe))
    rows = sorted((r for _, r in results if isinstance(r, dict)), key=lambda r: r["r6"], reverse=True)
    return rows, [(s, str(r)) for s, r in results if not isinstance(r, dict)]


def report(rows, failed, top, holdings=(), live=False, when=""):
    """Markdown report: top momentum leaders in an uptrend, then the user's holdings."""
    pct = lambda x: f"{x * 100:+.1f}%"
    line = lambda i, r: (f"| {i} | {r['symbol']} | {r['name']} | {r['sector']} | {r['close']:.2f} | {pct(r['r1'])} | "
                         f"{pct(r['r3'])} | {pct(r['r6'])} | {r['age']} | {r['action']} |")
    head = ["| # | Ticker | Company | Sector | Close | 1m | 3m | 6m | Trend bars | Action |", "|---|---|---|---|---|---|---|---|---|---|"]
    leaders = [r for r in rows if r["uptrend"]]
    out = [f"## Stock scan {when}" + (" (LIVE, provisional: today's bar is not closed)" if live else ""), "",
           f"Scanned {len(rows)} stocks, {len(leaders)} in a confirmed uptrend "
           f"(close above {LONG}-day average and fast average above slow). {len(failed)} failed to load.", "",
           f"### Top {top} by 6-month return, uptrend only", "", *head,
           *(line(i, r) for i, r in enumerate(leaders[:top], 1))]
    fresh = [r for r in leaders if r["action"] == "BUY"]
    out += ["", "### New uptrends (flipped up on the latest bar)", ""]
    out += [*head, *(line(i, r) for i, r in enumerate(fresh, 1))] if fresh else ["None."]
    if holdings:
        by = {r["symbol"]: r for r in rows}
        out += ["", "### Your holdings", "", "| Ticker | Close | 6m | Trend | Bars | Action |", "|---|---|---|---|---|---|"]
        for h in holdings:
            r = by.get(h)
            if r is None:
                out.append(f"| {h} | no data | | | | |")
                continue
            act = "hold" if r["signal"] == "buy" else "SELL" if r["age"] == 1 else "SELL (trend has been down)"
            out.append(f"| {h} | {r['close']:.2f} | {pct(r['r6'])} | {'up' if r['signal'] == 'buy' else 'down'} | {r['age']} | {act} |")
    out += ["", "Not investment advice. Ranking uses price history only, no company fundamentals."]
    return "\n".join(out)
