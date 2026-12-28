"""python -m revx_bot backtest|paper|signals|scan ..."""
import argparse
import datetime as dt
import time

from .api import INTERVALS, fetch_best_bid_ask, fetch_candles
from .backtest import backtest
from .paper import PaperAccount
from .scan import report, scan, sp500
from .stocks import action, fetch_daily, regime
from .strategy import signal


def iso(ms):
    return dt.datetime.fromtimestamp(ms / 1000, dt.UTC).strftime("%Y-%m-%d %H:%M")


def cmd_backtest(a):
    candles = fetch_candles(a.pair, a.interval)
    r = backtest(candles, a.fast, a.slow, a.cash, a.fee, a.slippage, a.stop_loss)
    print(f"{a.pair} {a.interval}m candles: {len(candles)} ({iso(candles[0]['start'])} .. {iso(candles[-1]['start'])} UTC)")
    print(f"SMA {a.fast}/{a.slow}, fee {a.fee:.2%}, slippage {a.slippage:.2%}, stop-loss {a.stop_loss:.1%}")
    print(f"  strategy:     {r['return_pct']:+.2f}%  (final {r['final']:.2f}, {r['trades']} trades, fees {r['fees']:.2f})")
    print(f"  buy and hold: {r['buy_and_hold_pct']:+.2f}%")
    print(f"  max drawdown: {r['max_drawdown_pct']:.2f}%")


def step(a, acct):
    """One decision using closed candles; fills at the live bid/ask. Returns a log line."""
    closes = [c["close"] for c in fetch_candles(a.pair, a.interval)[:-1]]  # last candle is still forming
    bid, ask = fetch_best_bid_ask(a.pair)
    now = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    sig, action = signal(closes, a.fast, a.slow), "hold"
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
            print(f"network error, retrying next tick: {e}", flush=True)
        if a.once:
            break
        time.sleep(a.poll)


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
        universe += [(h, h, "(holding)") for h in holdings if h not in known]
        rows, failed = scan(universe, a.fast, a.slow, a.live)
        now = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M UTC")
        print(report(rows, failed, a.top, holdings, a.live, now), flush=True)
        if len(failed) > len(universe) // 2:
            raise SystemExit(f"scan failed for {len(failed)} of {len(universe)} symbols, e.g. {failed[:3]}")
        if not a.watch:
            break
        time.sleep(a.watch)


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
    sub.choices["backtest"].add_argument("--slippage", type=float, default=0.0003)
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
    s.add_argument("--top", type=int, default=15)
    s.add_argument("--fast", type=int, default=20)
    s.add_argument("--slow", type=int, default=50)
    s.add_argument("--holdings", default="holdings.txt", help="file with tickers you own, one per line")
    s.add_argument("--live", action="store_true", help="include today's unfinished bar (provisional)")
    s.add_argument("--watch", type=int, default=0, help="repeat every N seconds")
    a = p.parse_args()
    if a.fast >= a.slow:
        p.error("--fast must be smaller than --slow")
    a.fn(a)


if __name__ == "__main__":
    main()
