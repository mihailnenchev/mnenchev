"""Replay the strategy over historical candles."""
from .paper import PaperAccount
from .strategy import signal


def backtest(candles, fast, slow, cash=1000.0, fee_rate=0.0009, slippage=0.0003, stop_loss=0.0, allow=None):
    """Decide on each candle's close, trade at the next candle's open (no look-ahead).

    `slippage` worsens every fill price, standing in for half the bid/ask spread.
    `allow[i]` False means the market filter is against buying at candle i's close: a buy becomes a sell.
    """
    acct = PaperAccount(cash=cash, fee_rate=fee_rate)
    closes, peak, max_dd = [], cash, 0.0
    for i, (prev, cur) in enumerate(zip(candles, candles[1:])):
        closes.append(prev["close"])
        sig = signal(closes, fast, slow)
        if sig == "buy" and allow is not None and not allow[i]:
            sig = "sell"
        if acct.stop_hit(prev["close"], stop_loss):
            acct.sell_all(cur["open"] * (1 - slippage), cur["start"], "stop-loss")
        elif sig == "buy":
            acct.buy_all(cur["open"] * (1 + slippage), cur["start"])
        elif sig == "sell":
            acct.sell_all(cur["open"] * (1 - slippage), cur["start"])
        eq = acct.equity(cur["close"])
        peak = max(peak, eq)
        max_dd = max(max_dd, 1 - eq / peak)
    final = acct.equity(candles[-1]["close"])
    hold = cash * candles[-1]["close"] / candles[0]["close"]
    return {
        "final": final,
        "return_pct": (final / cash - 1) * 100,
        "buy_and_hold_pct": (hold / cash - 1) * 100,
        "max_drawdown_pct": max_dd * 100,
        "trades": len(acct.trades),
        "fees": sum(t["fee"] for t in acct.trades),
    }
