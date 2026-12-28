"""Market scanner: rank a stock universe by momentum, keep only confirmed uptrends."""
import csv
import io
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from .rotation import decide
from .stocks import action, fetch_daily, regime
from .strategy import sma

SP500_CSV = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
M1, M3, M6, LONG = 21, 63, 126, 200  # trading days


def sp500():
    """[(yahoo ticker, name, sector, date added)] from a community-maintained list of S&P 500 members."""
    with urllib.request.urlopen(SP500_CSV, timeout=20) as resp:
        rows = csv.DictReader(io.StringIO(resp.read().decode()))
        return [(r["Symbol"].replace(".", "-"), r["Security"], r["GICS Sector"], r["Date added"]) for r in rows]


def analyse(closes, fast, slow):
    """Momentum and trend facts for one stock, or None if history is too short."""
    if len(closes) <= max(LONG, M6):
        return None
    ret = lambda n: closes[-1] / closes[-1 - n] - 1
    sig, age = regime(closes, fast, slow)
    return {
        "close": closes[-1], "r1": ret(M1), "r3": ret(M3), "r6": ret(M6),
        "above_long": closes[-1] > sma(closes, LONG), "signal": sig, "age": age, "action": action(sig, age),
        "spark": [round(c, 2) for c in closes[-M6 - 1::3]],  # ~6 months of closes for a small trend line
    }


def scan(universe, fast=20, slow=50, live=False, workers=8):
    """Returns (rows sorted by 6-month return, failed symbols). Every row carries `uptrend`."""
    def one(item):
        sym, name, sector = item[:3]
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


def view(rows, failed, top, exit_rank, holdings=(), live=False, when=""):
    """Everything a report shows, with one КУПИ / ДРЪЖ / ПРОДАЙ action per stock (rules: rotation.decide)."""
    leaders = [r for r in rows if r["uptrend"]]
    ranked = [r["symbol"] for r in leaders]
    sell, buy, hold = decide(ranked, list(holdings), top, exit_rank)
    by, rank = {r["symbol"]: r for r in rows}, {s: i for i, s in enumerate(ranked, 1)}
    owned = []
    for h in holdings:
        if h not in by:
            owned.append({"symbol": h, "row": None, "rank": None, "action": "провери ръчно", "reason": "не се зареди"})
        elif h in hold:
            owned.append({"symbol": h, "row": by[h], "rank": rank[h], "action": "ДРЪЖ", "reason": f"в първите {exit_rank}"})
        else:
            why = f"излезе от първите {exit_rank}" if h in rank else "вече не е във възходящ тренд"
            owned.append({"symbol": h, "row": by[h], "rank": rank.get(h), "action": "ПРОДАЙ", "reason": why})
    return {
        "when": when, "live": live, "scanned": len(rows), "uptrend": len(leaders), "failed": len(failed),
        "top": top, "exit_rank": exit_rank, "holdings": owned,
        "leaders": [dict(r, rank=i, label="КУПИ" if r["symbol"] in buy else "ДРЪЖ" if r["symbol"] in hold else "наблюдавай")
                    for i, r in enumerate(leaders[:exit_rank], 1)],
    }


def report(v):
    """Markdown report in Bulgarian from a `view`."""
    pct = lambda x: f"{x * 100:+.1f}%"
    bold = lambda a: f"**{a}**" if a in ("КУПИ", "ПРОДАЙ") else a
    out = [f"## Скенер на акции {v['when']}" + (" (НА ЖИВО, предварително: днешната свещ не е затворена)" if v["live"] else ""), "",
           f"Сканирани {v['scanned']} акции, {v['uptrend']} във възходящ тренд (цена над {LONG}-дневната средна и "
           f"бърза средна над бавната). Незаредени: {v['failed']}.", "",
           f"Правило: държиш до {v['top']} акции. Купуваш от върха на класирането, докато има свободни места; "
           f"продаваш акция, когато излезе от първите {v['exit_rank']} или трендът ѝ се обърне надолу.", "",
           f"### Класиране: първите {v['exit_rank']} по ръст за 6 месеца", "",
           "| # | Тикер | Компания | Сектор | Цена | 1 м. | 3 м. | 6 м. | Тренд (дни) | Действие |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    out += [f"| {r['rank']} | {r['symbol']} | {r['name']} | {r['sector']} | {r['close']:.2f} | {pct(r['r1'])} | {pct(r['r3'])} | "
            f"{pct(r['r6'])} | {r['age']} | {bold(r['label'])} |" for r in v["leaders"]]
    out += ["", "### Твоите акции (holdings.txt)", ""]
    if v["holdings"]:
        out += ["| Тикер | Цена | 6 м. | Място | Действие | Причина |", "|---|---|---|---|---|---|"]
        for h in v["holdings"]:
            r = h["row"]
            if r is None:
                out.append(f"| {h['symbol']} | няма данни | | | {h['action']} | {h['reason']} |")
            else:
                out.append(f"| {h['symbol']} | {r['close']:.2f} | {pct(r['r6'])} | {h['rank'] or '-'} | {bold(h['action'])} | {h['reason']} |")
    else:
        out.append(f"Файлът е празен, затова първите {v['top']} са отбелязани с КУПИ. Впиши притежаваните тикери, "
                   "за да получаваш ДРЪЖ и ПРОДАЙ.")
    out += ["", "Не е инвестиционен съвет. Класирането е само по цени. В backtest за 2017–2026 г. това правило "
            "не изпревари индекса (виж README)."]
    return "\n".join(out)
