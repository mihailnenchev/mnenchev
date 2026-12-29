"""python -m revx_bot backtest|paper|signals|scan|rotation ..."""
import argparse
import os
import datetime as dt
import sys
import time

from .api import INTERVALS, fetch_best_bid_ask, fetch_candles
from .backtest import backtest
from .paper import PaperAccount
import bisect

from .rotation import WINDOW, backtest_rotation, equal_weight_curve, load_history, make_score, single_curve, stats
from .page import render
from .scan import report, scan, sp500, view
from .stocks import action, fetch_daily, regime
from .strategy import filtered, market_up, signal


def iso(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.UTC).strftime("%Y-%m-%d %H:%M")


MARKET = "BTC-EUR"  # the market filter looks at Bitcoin


def market_closes(a, own):
    """Closed-candle closes of the market pair; reuses `own` when the pair is the market itself."""
    return own if a.pair == MARKET else [c["close"] for c in fetch_candles(MARKET, a.interval)[:-1]]


def decide(a, closes):
    """The strategy's signal for this pair, after the market filter."""
    sig = signal(closes, a.fast, a.slow)
    return filtered(sig, market_closes(a, closes), a.market_filter) if a.market_filter and sig == "buy" else sig


def cmd_backtest(a):
    candles = fetch_candles(a.pair, a.interval)
    allow = None
    if a.market_filter:
        market = candles if a.pair == MARKET else fetch_candles(MARKET, a.interval)
        seen, k, allow = [], 0, []
        for c in candles:  # market closes known at each of this pair's candle closes
            while k < len(market) and market[k]["start"] <= c["start"]:
                seen.append(market[k]["close"])
                k += 1
            allow.append(market_up(seen, a.market_filter))
    r = backtest(candles, a.fast, a.slow, a.cash, a.fee, a.slippage, a.stop_loss, allow)
    print(f"{a.pair} {a.interval}m candles: {len(candles)} ({iso(candles[0]['start'])} .. {iso(candles[-1]['start'])} UTC)")
    print(f"SMA {a.fast}/{a.slow}, fee {a.fee:.2%}, slippage {a.slippage:.2%}, stop-loss {a.stop_loss:.1%}, "
          f"market filter {'BTC > SMA' + str(a.market_filter) if a.market_filter else 'off'}")
    print(f"  strategy:     {r['return_pct']:+.2f}%  (final {r['final']:.2f}, {r['trades']} trades, fees {r['fees']:.2f})")
    print(f"  buy and hold: {r['buy_and_hold_pct']:+.2f}%")
    print(f"  max drawdown: {r['max_drawdown_pct']:.2f}%")


def step(a, acct):
    """One decision using closed candles; fills at the live bid/ask. Returns a log line."""
    closes = [c["close"] for c in fetch_candles(a.pair, a.interval)[:-1]]  # last candle is still forming
    bid, ask = fetch_best_bid_ask(a.pair)
    now = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    sig, action = decide(a, closes), "hold"
    if not acct.started:
        acct.started, acct.start_price, acct.start_cash, acct.pair = now, ask, acct.cash, a.pair
    acct.last_check, acct.last_price, acct.last_signal = now, bid, sig or ""
    if acct.stop_hit(bid, a.stop_loss):
        acct.sell_all(bid, now, "stop-loss")
        action = "SELL (stop-loss)"
    elif sig == "buy" and acct.buy_all(ask, now):
        action = "BUY"
    elif sig == "sell" and acct.sell_all(bid, now):
        action = "SELL"
    acct.save(a.state)
    return f"{now} bid {bid} ask {ask} signal {sig} -> {action}; equity {acct.equity(bid):.2f}"


def cmd_paper(a):
    acct = PaperAccount.load(a.state, cash=a.cash, fee_rate=a.fee)
    print(f"PAPER TRADING (virtual money) {a.pair}, state file {a.state}")
    while True:
        try:
            print(step(a, acct), flush=True)
        except OSError as e:  # network hiccup: keep the loop alive
            if a.once:
                raise SystemExit(f"network error: {e}")
            print(f"network error, retrying next tick: {e}", flush=True)
        if a.once:
            break
        time.sleep(a.poll)


def paper_report(accounts, when):
    """Markdown status of paper accounts (Bulgarian): value, position, result vs simply holding, trades."""
    out = [f"## Крипто робот: симулация {when}", "",
           "Виртуални пари. Цените са реални, от Revolut X; към борсата не се изпращат поръчки.", "",
           "| Двойка | Стойност | Резултат | Само държане | Позиция | Сигнал | Сделки | Такси | Старт |",
           "|---|---|---|---|---|---|---|---|---|"]
    for a in accounts:
        if not a.started:
            continue
        eq = a.equity(a.last_price)
        pos = f"{a.qty:.6f} (вход {a.entry_price:.2f})" if a.qty else "в кеш"
        out.append(f"| {a.pair} | {eq:.2f} EUR | {eq / a.start_cash - 1:+.2%} | {a.last_price / a.start_price - 1:+.2%} | {pos} | "
                   f"{a.last_signal or '-'} | {len(a.trades)} | {sum(t['fee'] for t in a.trades):.2f} EUR | {a.started[:10]} |")
    trades = sorted(((t, a.pair) for a in accounts for t in a.trades), key=lambda x: x[0]["when"], reverse=True)[:15]
    out += ["", "### Последни сделки", ""]
    if trades:
        out += ["| Кога (UTC) | Двойка | Действие | Цена | Количество | Причина |", "|---|---|---|---|---|---|"]
        out += [f"| {t['when'][:16].replace('T', ' ')} | {p} | {'КУПИ' if t['side'] == 'buy' else 'ПРОДАЙ'} | {t['price']:.2f} | "
                f"{t['qty']:.6f} | {t.get('reason', 'сигнал').replace('signal', 'сигнал')} |" for t, p in trades]
    else:
        out.append("Още няма сделки.")
    return "\n".join(out)


def cmd_paper_report(a):
    accounts = [PaperAccount.load(p) for p in a.states]
    print(paper_report(accounts, dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")))


def cmd_strongest(a):
    """One check of the "strongest coins" paper portfolios; prints the Markdown report of every portfolio in the folder."""
    import glob
    from .api import fetch_pairs
    from .strongest import Portfolio, most_traded, report, targets
    candles = {}
    for pair in (fetch_pairs("EUR") if a.all_eur else a.pairs):
        try:
            candles[pair] = fetch_candles(pair, a.interval)[:-1]  # the last candle is still forming
        except (OSError, KeyError, ValueError) as e:
            if not a.all_eur:
                raise SystemExit(f"network error: {e}")
            print(f"skipped {pair}: {e}", file=sys.stderr)  # one broken pair must not stop the scan
        time.sleep(1)
    market = [c["close"] for c in candles[MARKET]] if MARKET in candles else [c["close"] for c in fetch_candles(MARKET, a.interval)[:-1]]
    now = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    for variant in a.variants:
        top, lookback = (int(x) for x in variant.split(":"))
        name, label = f"top{top}-{lookback}", ""
        followed = list(candles)
        if a.all_eur:
            followed = most_traded(candles, a.all_eur, max(a.slow, a.market_filter, lookback))
            name = f"wide{a.all_eur}-{name}"
            label = f"От {a.all_eur}-те най-търгувани: най-силните {top} ({lookback} дни)"
        path = os.path.join(a.state_dir, name + ".json")
        f = Portfolio.load(path, top=top, lookback=lookback, cash=a.cash, fee_rate=a.fee, label=label)
        want = targets({p: [c["close"] for c in candles[p]] for p in followed}, market, top, lookback, a.fast, a.slow, a.market_filter)
        lost = [p for p in f.qty if p not in candles]  # no price today: keep it rather than sell blind
        bids = {p: candles[p][-1]["close"] for p in followed} | {p: f.last_prices[p] for p in lost}
        asks = dict(bids)
        for p in set(want) | (set(f.qty) - set(lost)):  # real order-book prices where a trade can happen
            bids[p], asks[p] = fetch_best_bid_ask(p)
            time.sleep(1)
        for action in f.step(want + lost, bids, asks, now):
            print(f"{name}: {action}", file=sys.stderr)
        f.save(path)
    print(report([Portfolio.load(p) for p in sorted(glob.glob(os.path.join(a.state_dir, "*.json")))]))


def cmd_live_check(a):
    """Read-only: proves the API key and the request signing work. Sends no orders."""
    from .live import Client
    client = Client.from_env()
    held = {k: v for k, v in client.balances().items() if v}
    print("Signed request accepted." + ("" if a.quiet else f" Available balances: {held or 'none'}"))


def cmd_live(a):
    from .live import Client, LiveAccount, step as live_step, too_early
    acct = LiveAccount.load(a.state, a.pair, a.budget)
    closes = [c["close"] for c in fetch_candles(a.pair, a.interval)[:-1]]
    bid, _ = fetch_best_bid_ask(a.pair)
    halted = os.environ.get("REVX_HALT", "") not in ("", "0") or os.path.exists(a.state + ".halt")
    waiting = too_early(a.not_before, dt.datetime.now(dt.UTC).date().isoformat())
    mode = (f"{'REAL ORDERS' if a.confirm_real_money else 'dry run'}{', HALTED' if halted else ''}"
            f"{', no buys before ' + a.not_before if waiting else ''}")
    halted = halted or waiting
    print(f"LIVE {a.pair} {mode}" if a.quiet else
          f"LIVE {a.pair} budget {acct.budget:.2f} EUR, cash {acct.cash:.2f}, qty {acct.qty:.8f}, {mode}")
    sig = decide(a, closes)
    try:
        line = live_step(acct, Client.from_env(), a.state, sig, bid, a.stop_loss,
                         confirm=a.confirm_real_money, halted=halted)
    finally:
        if a.confirm_real_money:  # dry runs leave no trace
            acct.mark(dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), bid, sig)
            acct.save(a.state)
    print(line.public if a.quiet else line)


def live_report(accounts, when):
    """Markdown scoreboard of the real-money accounts (Bulgarian). Percentages and prices only, never amounts."""
    out = [f"## Крипто робот с реални пари: {when}", "",
           "Резултатът е спрямо бюджета на всяка двойка; „Само държане“ е какво би станало, ако монетата беше "
           "купена при старта и просто държана. Суми не се показват, защото страницата е публична.", "",
           "| Двойка | Робот | Само държане | Позиция | Сигнал | Сделки | Последна проверка (UTC) | Старт |",
           "|---|---|---|---|---|---|---|---|"]
    live = [a for a in accounts if a.started and a.start_price]
    for a in live:
        pos = f"държи (вход {a.entry_price:.4g})" if a.qty else "в кеш"
        out.append(f"| {a.pair} | {(a.cash + a.qty * a.last_price) / a.budget - 1:+.2%} | {a.last_price / a.start_price - 1:+.2%} | "
                   f"{pos} | {a.last_signal or '-'} | {len(a.trades)} | {a.last_check[:16].replace('T', ' ')} | {a.started[:10]} |")
    if live:
        total = sum(a.budget for a in live)
        out.append(f"| **Общо** | **{sum(a.cash + a.qty * a.last_price for a in live) / total - 1:+.2%}** | "
                   f"**{sum(a.budget * a.last_price / a.start_price for a in live) / total - 1:+.2%}** | | | "
                   f"{sum(len(a.trades) for a in live)} | | |")
    trades = sorted(((t, a.pair) for a in accounts for t in a.trades), key=lambda x: x[0]["when"], reverse=True)[:15]
    out += ["", "### Последни сделки", ""]
    if trades:
        out += ["| Кога (UTC) | Двойка | Действие | Цена | Причина |", "|---|---|---|---|---|"]
        out += [f"| {t['when'][:16].replace('T', ' ')} | {p} | {'КУПИ' if t['side'] == 'buy' else 'ПРОДАЙ'} | {t['price']:.6g} | "
                f"{t.get('reason', 'signal').replace('signal', 'сигнал')} |" for t, p in trades]
    else:
        out.append("Още няма сделки.")
    return "\n".join(out)


def cmd_live_report(a):
    from .live import LiveAccount
    accounts = [LiveAccount.load(p, os.path.basename(p)[:-5], 1.0) for p in a.states]
    print(live_report(accounts, dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")))


def cmd_live_test(a):
    """Buy a few euros of the pair and sell it straight back: proves the whole order path with real money."""
    import tempfile
    from .live import Client, LiveAccount, step as live_step
    if not 1 <= a.amount <= 10:
        raise SystemExit("--amount must be between 1 and 10 EUR")
    client = Client.from_env()
    bid, _ = fetch_best_bid_ask(a.pair)
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "test.json")
        acct = LiveAccount.load(path, a.pair, a.amount)
        print(live_step(acct, client, path, "buy", bid, 0.0, confirm=a.confirm_real_money))
        if not a.confirm_real_money:
            return
        if acct.qty <= 0:
            raise SystemExit("the buy did not fill; nothing to sell")
        time.sleep(3)
        try:
            print(live_step(acct, client, path, "sell", bid, 0.0, confirm=True))
        finally:
            for t in acct.trades:
                print(f"  {t['side']}: {t['qty']} at {t['price']} = {t['amount']} EUR, fee {t['fee']} {t['fee_currency']}, {t['status']}")
            if acct.qty > 0:
                print(f"  WARNING: {acct.qty:.8f} {a.pair.split('-')[0]} from this test is still unsold")
        print(f"Round trip cost: {a.amount - acct.cash:.4f} EUR of {a.amount:.2f}")


def cmd_signals(a):
    print(f"Daily signals, SMA {a.fast}/{a.slow}, closed bars only. Backtest: fee {a.fee:.2%}, slippage {a.slippage:.2%}")
    print(f"{'symbol':<8}{'last bar':<12}{'close':>10} {'cur':<4}{'trend':<6}{'bars':>5}  {'ACTION':<9}{'strategy':>10}{'buy&hold':>10}{'max DD':>9}")
    for sym in a.symbols:
        try:
            meta, candles = fetch_daily(sym, a.range)
        except (OSError, KeyError, TypeError, IndexError) as e:
            print(f"{sym:<8}error: {e}")
            continue
        if len(candles) < a.slow + 1:
            print(f"{sym:<8}not enough history ({len(candles)} bars)")
            continue
        sig, age = regime([c["close"] for c in candles], a.fast, a.slow)
        r = backtest(candles, a.fast, a.slow, 1000.0, a.fee, a.slippage, a.stop_loss)
        last = candles[-1]
        print(f"{sym:<8}{iso(last['start'])[:10]:<12}{last['close']:>10.2f} {meta.get('currency', ''):<4}"
              f"{'up' if sig == 'buy' else 'down' if sig == 'sell' else '-':<6}{age:>5}  {action(sig, age):<9}"
              f"{r['return_pct']:>+9.1f}%{r['buy_and_hold_pct']:>+9.1f}%{r['max_drawdown_pct']:>8.1f}%")


def read_tickers(path):
    try:
        with open(path) as f:
            return [ln.split("#")[0].strip().upper() for ln in f if ln.split("#")[0].strip()]
    except FileNotFoundError:
        return []


def cmd_scan(a):
    holdings = read_tickers(a.holdings)
    while True:
        universe = sp500()
        known = {u[0] for u in universe}
        universe += [(h, h, "(твоя)", "") for h in holdings if h not in known]
        rows, failed = scan(universe, a.fast, a.slow, a.live)
        now = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")
        v = view(rows, failed, a.top, a.exit_rank, holdings, a.live, now)
        print(report(v), flush=True)
        if a.html:
            os.makedirs(os.path.dirname(os.path.abspath(a.html)), exist_ok=True)
            with open(a.html, "w", encoding="utf-8") as f:
                f.write(render(v))
        if len(failed) > len(universe) // 2:
            raise SystemExit(f"scan failed for {len(failed)} of {len(universe)} symbols, e.g. {failed[:3]}")
        if not a.watch:
            break
        time.sleep(a.watch)


def cmd_rotation(a):
    members = sp500()
    calendar, data, failed = load_history([m[0] for m in members], a.years)
    lo = max(WINDOW, bisect.bisect_left(calendar, dt.date.fromisoformat(a.start)) if a.start else 0)
    hi = bisect.bisect_right(calendar, dt.date.fromisoformat(a.end)) if a.end else len(calendar)
    # Only stocks already in the index when the test starts: later entrants got in BECAUSE they soared,
    # so ranking them by momentum in hindsight inflates the result enormously.
    symbols = [m[0] for m in members if m[0] in data and (a.all_members or (m[3] and m[3] < calendar[lo].isoformat()))]
    run = lambda offset: backtest_rotation(
        calendar, data, symbols, a.top, a.exit_rank, a.rebalance, fee=a.fee, slippage=a.slippage,
        score=make_score(a.score, not a.no_trend, a.fast, a.slow), window=WINDOW,
        regime="SPY" if a.regime else None, start=lo + offset, end=hi)
    r = run(0)
    curves = [(f"Rotation top {a.top}", r["curve"]),
              ("Same stocks, equal weight", equal_weight_curve(calendar, data, symbols, start=lo, end=hi)),
              ("SPY buy and hold", single_curve(calendar, data["SPY"], start=lo, end=hi))]
    print(f"Period {calendar[lo]} .. {calendar[hi - 1]}, {len(symbols)} stocks"
          f" ({'ALL current members: hindsight-biased' if a.all_members else 'members since before the start'}), {len(failed)} failed to load")
    print(f"Rules: score {a.score}, uptrend filter {'off' if a.no_trend else 'on'}, market filter {'on' if a.regime else 'off'}, "
          f"top {a.top}, exit rank {a.exit_rank}, rebalance every {a.rebalance} days, fee {a.fee:.2%}, slippage {a.slippage:.2%}")
    print(f"Rotation made {r['trades']} trades, fees {r['fees'] / r['start_cash']:.0%} of starting capital\n")
    all_stats = [(n, stats(c)) for n, c in curves]
    print(f"{'':<28}{'total':>10}{'per year':>10}{'max drop':>10}")
    for n, st in all_stats:
        print(f"{n:<28}{st['total']:>+10.1%}{st['cagr']:>+10.1%}{st['max_dd']:>10.1%}")
    print("\nBy year:  " + "  ".join(f"{y}" for y in all_stats[0][1]["yearly"]))
    for n, st in all_stats:
        print(f"{n[:9]:<10}" + "  ".join(f"{v:>+4.0%}" for v in st["yearly"].values()))
    if a.rebalance > 1:  # the same rule started on other days: a wide spread means the headline number is luck
        step = max(1, a.rebalance // 5)
        luck = [stats(run(o)["curve"])["cagr"] for o in range(step, a.rebalance, step)] + [all_stats[0][1]["cagr"]]
        print(f"\nTiming luck: per-year return with {len(luck)} different rebalance days: "
              f"min {min(luck):+.1%}, average {sum(luck) / len(luck):+.1%}, max {max(luck):+.1%}")


def main():
    p = argparse.ArgumentParser(prog="revx_bot")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn in (("backtest", cmd_backtest), ("paper", cmd_paper)):
        s = sub.add_parser(name)
        s.set_defaults(fn=fn)
        s.add_argument("--pair", default="BTC-EUR")
        s.add_argument("--interval", type=int, default=60, choices=INTERVALS, help="candle size, minutes")
        s.add_argument("--fast", type=int, default=20)
        s.add_argument("--slow", type=int, default=50)
        s.add_argument("--cash", type=float, default=1000.0, help="starting virtual cash")
        s.add_argument("--fee", type=float, default=0.0009)
        s.add_argument("--stop-loss", type=float, default=0.0, help="e.g. 0.05 = sell 5%% below entry")
        s.add_argument("--market-filter", type=int, default=0, help="only buy while BTC is above its N-candle average (0 = off)")
    sub.choices["backtest"].add_argument("--slippage", type=float, default=0.0003)
    s = sub.add_parser("paper-report", help="status of paper-trading state files as Markdown")
    s.set_defaults(fn=cmd_paper_report)
    s.add_argument("states", nargs="+")
    s = sub.add_parser("strongest", help="paper portfolios that hold only the strongest coins (virtual money)")
    s.set_defaults(fn=cmd_strongest)
    s.add_argument("--pairs", nargs="+", default=[])
    s.add_argument("--all-eur", type=int, default=0, metavar="N",
                   help="follow every EUR pair on Revolut X and pick from the N most traded (instead of --pairs)")
    s.add_argument("--variants", nargs="+", default=["2:90"], help="TOP:LOOKBACK, e.g. 2:90 = strongest 2 by 90-candle gain")
    s.add_argument("--state-dir", default="state/strongest")
    s.add_argument("--interval", type=int, default=1440, choices=INTERVALS)
    s.add_argument("--fast", type=int, default=20)
    s.add_argument("--slow", type=int, default=50)
    s.add_argument("--market-filter", type=int, default=100)
    s.add_argument("--cash", type=float, default=1000.0)
    s.add_argument("--fee", type=float, default=0.0009)
    s = sub.add_parser("live-check", help="read-only test of the Revolut X API key (no orders)")
    s.set_defaults(fn=cmd_live_check)
    s.add_argument("--quiet", action="store_true", help="do not print balances (for public logs)")
    s = sub.add_parser("live", help="one real-money decision on Revolut X; a dry run unless --confirm-real-money")
    s.set_defaults(fn=cmd_live)
    s.add_argument("--pair", default="BTC-EUR")
    s.add_argument("--interval", type=int, default=1440, choices=INTERVALS)
    s.add_argument("--fast", type=int, default=20)
    s.add_argument("--slow", type=int, default=50)
    s.add_argument("--budget", type=float, default=200.0, help="EUR this bot may use (hard cap 200)")
    s.add_argument("--stop-loss", type=float, default=0.0)
    s.add_argument("--market-filter", type=int, default=100, help="only buy while BTC is above its N-candle average (0 = off)")
    s.add_argument("--state", default="live_state.json")
    s.add_argument("--not-before", default="", metavar="YYYY-MM-DD", help="send no buy orders before this UTC date")
    s.add_argument("--confirm-real-money", action="store_true", help="actually send orders")
    s.add_argument("--quiet", action="store_true", help="leave amounts out of the output (for public logs)")
    s = sub.add_parser("live-report", help="public scoreboard of live state files (named PAIR.json) as Markdown, no amounts")
    s.set_defaults(fn=cmd_live_report)
    s.add_argument("states", nargs="+")
    s = sub.add_parser("live-test", help="tiny real round trip (buy, then sell) to prove the order path")
    s.set_defaults(fn=cmd_live_test)
    s.add_argument("--pair", default="BTC-EUR")
    s.add_argument("--amount", type=float, default=5.0, help="EUR to buy and sell back (1-10)")
    s.add_argument("--confirm-real-money", action="store_true", help="actually send orders")
    s = sub.add_parser("signals", help="daily stock signals to execute by hand")
    s.set_defaults(fn=cmd_signals)
    s.add_argument("symbols", nargs="+", help="Yahoo Finance tickers, e.g. AAPL MSFT")
    s.add_argument("--range", default="2y", help="history to load, e.g. 1y, 2y, 5y")
    s.add_argument("--fast", type=int, default=20)
    s.add_argument("--slow", type=int, default=50)
    s.add_argument("--fee", type=float, default=0.0025, help="assumed broker fee per trade")
    s.add_argument("--slippage", type=float, default=0.0005)
    s.add_argument("--stop-loss", type=float, default=0.0)
    sub.choices["paper"].add_argument("--state", default="paper_state.json")
    sub.choices["paper"].add_argument("--poll", type=int, default=60, help="seconds between checks")
    sub.choices["paper"].add_argument("--once", action="store_true", help="run a single check and exit")
    s = sub.add_parser("scan", help="rank the S&P 500 by momentum, uptrends only")
    s.set_defaults(fn=cmd_scan)
    s.add_argument("--top", type=int, default=10, help="portfolio size")
    s.add_argument("--exit-rank", type=int, default=20, help="sell a holding once it ranks below this")
    s.add_argument("--fast", type=int, default=20)
    s.add_argument("--slow", type=int, default=50)
    s.add_argument("--holdings", default="holdings.txt", help="file with tickers you own, one per line")
    s.add_argument("--live", action="store_true", help="include today's unfinished bar (provisional)")
    s.add_argument("--watch", type=int, default=0, help="repeat every N seconds")
    s.add_argument("--html", help="also write the report as a phone-friendly web page to this file")
    s = sub.add_parser("rotation", help="backtest the scan's buy/hold/sell rules as a portfolio")
    s.set_defaults(fn=cmd_rotation)
    s.add_argument("--years", type=int, default=10)
    s.add_argument("--top", type=int, default=10)
    s.add_argument("--exit-rank", type=int, default=20)
    s.add_argument("--rebalance", type=int, default=5, help="trading days between decisions")
    s.add_argument("--fast", type=int, default=20)
    s.add_argument("--slow", type=int, default=50)
    s.add_argument("--fee", type=float, default=0.0025, help="assumed broker fee per trade")
    s.add_argument("--slippage", type=float, default=0.0005)
    s.add_argument("--all-members", action="store_true", help="include stocks that joined the index later (biased)")
    s.add_argument("--score", default="r6", choices=("r6", "r12_1", "radj"), help="ranking measure")
    s.add_argument("--no-trend", action="store_true", help="rank all stocks, not only confirmed uptrends")
    s.add_argument("--regime", action="store_true", help="hold cash while SPY is below its 200-day average")
    s.add_argument("--start", help="first decision day, YYYY-MM-DD")
    s.add_argument("--end", help="last day, YYYY-MM-DD")
    a = p.parse_args()
    if getattr(a, "fast", 0) >= getattr(a, "slow", 1):
        p.error("--fast must be smaller than --slow")
    from .live import LiveError
    try:
        a.fn(a)
    except LiveError as e:
        raise SystemExit(f"live trading error: {e}")


if __name__ == "__main__":
    main()
