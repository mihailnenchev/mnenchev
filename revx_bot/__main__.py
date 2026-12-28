"""python -m revx_bot backtest|paper ..."""
import argparse
import datetime as dt
import time

from .api import INTERVALS, fetch_best_bid_ask, fetch_candles
from .backtest import backtest
from .paper import PaperAccount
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
    sub.choices["paper"].add_argument("--state", default="paper_state.json")
    sub.choices["paper"].add_argument("--poll", type=int, default=60, help="seconds between checks")
    sub.choices["paper"].add_argument("--once", action="store_true", help="run a single check and exit")
    a = p.parse_args()
    if a.fast >= a.slow:
        p.error("--fast must be smaller than --slow")
    a.fn(a)


if __name__ == "__main__":
    main()
