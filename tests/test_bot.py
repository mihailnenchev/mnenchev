import unittest

from revx_bot.backtest import backtest
from revx_bot.paper import PaperAccount
from revx_bot.strategy import signal


def candles(prices):
    return [{"start": i, "open": p, "high": p, "low": p, "close": p, "volume": 1} for i, p in enumerate(prices)]


class Tests(unittest.TestCase):
    def test_signal(self):
        self.assertIsNone(signal([1, 2], 2, 3))
        self.assertEqual(signal([1, 2, 3, 4], 2, 4), "buy")
        self.assertEqual(signal([4, 3, 2, 1], 2, 4), "sell")

    def test_round_trip_charges_fee_twice(self):
        a = PaperAccount(cash=1000, fee_rate=0.01)
        self.assertTrue(a.buy_all(100, "t"))
        self.assertFalse(a.buy_all(100, "t"))
        self.assertAlmostEqual(a.qty, 9.9)
        self.assertTrue(a.sell_all(100, "t"))
        self.assertAlmostEqual(a.cash, 980.1)
        self.assertFalse(a.sell_all(100, "t"))

    def test_stop(self):
        a = PaperAccount(cash=1000)
        a.buy_all(100, "t")
        self.assertFalse(a.stop_hit(96, 0.05))
        self.assertTrue(a.stop_hit(95, 0.05))
        self.assertFalse(a.stop_hit(1, 0.0))

    def test_backtest_no_lookahead(self):
        # flat then a jump: the buy fills at the open AFTER the signal candle, so the jump itself is missed
        r = backtest(candles([10, 10, 10, 20, 20, 20]), 1, 3, fee_rate=0, slippage=0)
        self.assertEqual(r["trades"], 1)
        self.assertAlmostEqual(r["final"], 1000)
        self.assertAlmostEqual(r["buy_and_hold_pct"], 100)

    def test_backtest_uptrend_profits(self):
        r = backtest(candles(list(range(10, 40))), 2, 5, fee_rate=0, slippage=0)
        self.assertGreater(r["return_pct"], 0)


if __name__ == "__main__":
    unittest.main()
