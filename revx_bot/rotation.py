"""Momentum rotation: hold the top-N uptrending stocks by 6-month return. Rules + portfolio backtest."""
import datetime as dt
from concurrent.futures import ThreadPoolExecutor

from .stocks import fetch_daily
from .strategy import sma

M6, LONG = 126, 200  # trading days


def momentum(closes, fast, slow):
    """6-month return if the stock is in a confirmed uptrend, else None. Needs LONG+1 closes."""
    if len(closes) <= LONG or closes[-1] <= sma(closes, LONG) or sma(closes, fast) <= sma(closes, slow):
        return None
    return closes[-1] / closes[-1 - M6] - 1


def decide(ranked, held, top, exit_rank):
    """ranked: uptrending symbols, best first. Returns (sell, buy, hold) lists.

    Sell a holding once it leaves the best `exit_rank`; fill free slots (up to `top`) from the top of the ranking.
    """
    keep = set(ranked[:exit_rank])
    hold = [s for s in held if s in keep]
    sell = [s for s in held if s not in keep]
    buy = [s for s in ranked[:top] if s not in hold][: max(0, top - len(hold))]
    return sell, buy, hold


def _day(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.UTC).date()


def load_history(symbols, years, benchmark="SPY", workers=8):
    """Returns (calendar, {symbol: {day: (open, close)}}, failed). The benchmark defines the calendar."""
    def one(sym):
        try:
            return sym, {_day(c["start"]): (c["open"], c["close"]) for c in fetch_daily(sym, f"{years}y")[1]}
        except Exception as e:
            return sym, e
    with ThreadPoolExecutor(workers) as pool:
        got = dict(pool.map(one, [benchmark, *symbols]))
    if not isinstance(got[benchmark], dict):
        raise RuntimeError(f"benchmark {benchmark} failed to load: {got[benchmark]}")
    return sorted(got[benchmark]), {s: d for s, d in got.items() if isinstance(d, dict)}, \
        [s for s, d in got.items() if not isinstance(d, dict)]


def backtest_rotation(calendar, data, symbols, top=10, exit_rank=20, rebalance=5, fast=20, slow=50,
                      fee=0.0025, slippage=0.0005, cash=10000.0):
    """Rank on a rebalance day's close, trade at the next day's open. Returns daily equity and stats."""
    opens = {s: [data[s].get(d, (None, None))[0] for d in calendar] for s in symbols}
    closes = {s: [data[s].get(d, (None, None))[1] for d in calendar] for s in symbols}
    start_cash, pos, last, pending, trades, fees = cash, {}, {}, None, 0, 0.0
    curve = []
    for i in range(LONG, len(calendar)):
        if pending:  # execute yesterday's decision at today's open
            sell, buy = pending
            for s in sell:
                px = (opens[s][i] or last[s]) * (1 - slippage)
                gross = pos.pop(s) * px
                cash += gross * (1 - fee)
                fees += gross * fee
                trades += 1
            for k, s in enumerate(buy):
                px = opens[s][i]
                if px is None:
                    continue
                budget = cash / (len(buy) - k)
                pos[s] = budget * (1 - fee) / (px * (1 + slippage))
                cash -= budget
                fees += budget * fee
                trades += 1
            pending = None
        for s in pos:
            if closes[s][i] is not None:
                last[s] = closes[s][i]
        curve.append((calendar[i], cash + sum(q * last[s] for s, q in pos.items())))
        if (i - LONG) % rebalance == 0 and i + 1 < len(calendar):
            scores = {}
            for s in symbols:
                window = closes[s][i - LONG: i + 1]
                if None not in window:
                    m = momentum(window, fast, slow)
                    if m is not None:
                        scores[s] = m
            for s in scores:
                last.setdefault(s, closes[s][i])
            ranked = sorted(scores, key=scores.get, reverse=True)
            sell, buy, _ = decide(ranked, list(pos), top, exit_rank)
            if sell or buy:
                pending = (sell, buy)
    return {"curve": curve, "trades": trades, "fees": fees, "start_cash": start_cash}


def equal_weight_curve(calendar, data, symbols, cash=10000.0):
    """All symbols, equal weight, rebalanced daily, no costs: the fair yardstick for the same universe."""
    closes = {s: [data[s].get(d, (None, None))[1] for d in calendar] for s in symbols}
    curve, eq = [], cash
    for i in range(LONG, len(calendar)):
        if i > LONG:
            rets = [closes[s][i] / closes[s][i - 1] - 1 for s in symbols if closes[s][i] and closes[s][i - 1]]
            eq *= 1 + (sum(rets) / len(rets) if rets else 0)
        curve.append((calendar[i], eq))
    return curve


def single_curve(calendar, series, cash=10000.0):
    base = series[calendar[LONG]][1]
    return [(d, cash * series[d][1] / base) for d in calendar[LONG:]]


def stats(curve):
    """Total return, yearly growth rate (CAGR), worst peak-to-trough drop, per-calendar-year returns."""
    first, final = curve[0][1], curve[-1][1]
    years = (curve[-1][0] - curve[0][0]).days / 365.25
    peak, dd = first, 0.0
    for _, v in curve:
        peak = max(peak, v)
        dd = max(dd, 1 - v / peak)
    by_year, prev = {}, first
    for d, v in curve:
        by_year[d.year] = v
    yearly = {}
    for y in sorted(by_year):
        yearly[y] = by_year[y] / prev - 1
        prev = by_year[y]
    return {"total": final / first - 1, "cagr": (final / first) ** (1 / years) - 1, "max_dd": dd, "yearly": yearly}
