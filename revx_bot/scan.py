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


def report(rows, failed, top, exit_rank, holdings=(), live=False, when=""):
    """Markdown report in Bulgarian with a КУПИ / ДРЪЖ / ПРОДАЙ action per stock (rules: rotation.decide)."""
    pct = lambda x: f"{x * 100:+.1f}%"
    leaders = [r for r in rows if r["uptrend"]]
    ranked = [r["symbol"] for r in leaders]
    sell, buy, hold = decide(ranked, list(holdings), top, exit_rank)
    label = lambda sym: "**КУПИ**" if sym in buy else "ДРЪЖ" if sym in hold else "наблюдавай"
    out = [f"## Скенер на акции {when}" + (" (НА ЖИВО, предварително: днешната свещ не е затворена)" if live else ""), "",
           f"Сканирани {len(rows)} акции, {len(leaders)} във възходящ тренд (цена над {LONG}-дневната средна и "
           f"бърза средна над бавната). Незаредени: {len(failed)}.", "",
           f"Правило: държиш до {top} акции. Купуваш от върха на класирането, докато има свободни места; "
           f"продаваш акция, когато излезе от първите {exit_rank} или трендът ѝ се обърне надолу.", "",
           f"### Класиране: първите {exit_rank} по ръст за 6 месеца", "",
           "| # | Тикер | Компания | Сектор | Цена | 1 м. | 3 м. | 6 м. | Тренд (дни) | Действие |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    out += [f"| {i} | {r['symbol']} | {r['name']} | {r['sector']} | {r['close']:.2f} | {pct(r['r1'])} | {pct(r['r3'])} | "
            f"{pct(r['r6'])} | {r['age']} | {label(r['symbol'])} |" for i, r in enumerate(leaders[:exit_rank], 1)]
    out += ["", "### Твоите акции (holdings.txt)", ""]
    if holdings:
        by, rank = {r["symbol"]: r for r in rows}, {s: i for i, s in enumerate(ranked, 1)}
        out += ["| Тикер | Цена | 6 м. | Място | Действие | Причина |", "|---|---|---|---|---|---|"]
        for h in holdings:
            r = by.get(h)
            if r is None:
                out.append(f"| {h} | няма данни | | | провери ръчно | не се зареди |")
            elif h in hold:
                out.append(f"| {h} | {r['close']:.2f} | {pct(r['r6'])} | {rank[h]} | ДРЪЖ | в първите {exit_rank} |")
            else:
                why = f"излезе от първите {exit_rank}" if h in rank else "вече не е във възходящ тренд"
                out.append(f"| {h} | {r['close']:.2f} | {pct(r['r6'])} | {rank.get(h, '-')} | **ПРОДАЙ** | {why} |")
    else:
        out.append(f"Файлът е празен, затова първите {top} са отбелязани с КУПИ. Впиши притежаваните тикери, "
                   "за да получаваш ДРЪЖ и ПРОДАЙ.")
    out += ["", "Не е инвестиционен съвет. Класирането е само по цени. В backtest за 2017–2026 г. това правило "
            "не изпревари индекса (виж README)."]
    return "\n".join(out)
