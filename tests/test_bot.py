import unittest

from revx_bot.backtest import backtest
from revx_bot.paper import PaperAccount
from revx_bot.scan import analyse, report
from revx_bot.stocks import action, parse_chart, regime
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

    def test_regime_age_and_action(self):
        self.assertEqual(regime([1, 1], 1, 3), (None, 0))
        self.assertEqual(regime([5, 5, 5, 9], 1, 3), ("buy", 1))
        self.assertEqual(regime([5, 5, 5, 9, 12, 15], 1, 3), ("buy", 3))
        self.assertEqual(regime([9, 9, 9, 5], 1, 3), ("sell", 1))
        self.assertEqual([action("buy", 1), action("buy", 2), action("sell", 1), action("sell", 4)],
                         ["BUY", "hold", "SELL", "stay out"])

    def test_parse_chart_adjusts_skips_gaps_and_drops_forming_bar(self):
        payload = {"chart": {"result": [{
            "meta": {"currency": "USD", "currentTradingPeriod": {"regular": {"start": 300, "end": 400}}},
            "timestamp": [100, 200, 300],
            "indicators": {
                "quote": [{"open": [10, None, 30], "high": [12, None, 33], "low": [9, None, 29],
                           "close": [10, None, 30], "volume": [1, None, 3]}],
                "adjclose": [{"adjclose": [5, None, 30]}],
            },
        }]}}
        _, during = parse_chart(payload, now=350)
        self.assertEqual([(c["start"], c["open"], c["close"]) for c in during], [(100000, 5, 5)])
        _, after = parse_chart(payload, now=450)
        self.assertEqual([c["close"] for c in after], [5, 30])

    def test_parse_chart_live_keeps_forming_bar(self):
        payload = {"chart": {"result": [{
            "meta": {"currentTradingPeriod": {"regular": {"start": 300, "end": 400}}}, "timestamp": [100, 300],
            "indicators": {"quote": [{k: [10, 30] for k in ("open", "high", "low", "close", "volume")}],
                           "adjclose": [{"adjclose": [10, 30]}]},
        }]}}
        self.assertEqual(len(parse_chart(payload, now=350, live=True)[1]), 2)

    def test_analyse_and_report(self):
        self.assertIsNone(analyse([1.0] * 200, 20, 50))
        up = analyse([100 + i for i in range(260)], 20, 50)
        self.assertTrue(up["above_long"])
        self.assertEqual(up["signal"], "buy")
        self.assertAlmostEqual(up["r6"], 359 / 233 - 1)
        down = analyse([400 - i for i in range(260)], 20, 50)
        self.assertEqual((down["above_long"], down["signal"]), (False, "sell"))
        rows = [dict(up, symbol="UP", name="Up Co", sector="Tech", uptrend=True),
                dict(down, symbol="DN", name="Down Co", sector="Tech", uptrend=False)]
        text = report(rows, [], 5, holdings=["DN", "ZZ"])
        top = text.split("### New uptrends")[0]
        self.assertIn("| UP |", top)
        self.assertNotIn("| DN |", top)
        self.assertIn("| DN | 141.00 |", text)
        self.assertIn("SELL (trend has been down)", text)
        self.assertIn("| ZZ | no data |", text)


if __name__ == "__main__":
    unittest.main()
