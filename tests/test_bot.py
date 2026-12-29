import unittest

from revx_bot.backtest import backtest
from revx_bot.paper import PaperAccount
import datetime as dt

from revx_bot.rotation import WINDOW, backtest_rotation, decide, make_score, momentum, stats
from revx_bot.__main__ import paper_report
from revx_bot.page import render
from revx_bot.scan import analyse, report, view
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
        text = report(view(rows, [], 5, 10, holdings=["DN", "ZZ"]))
        ranking = text.split("### Твоите акции")[0]
        self.assertIn("| UP |", ranking)
        self.assertIn("**КУПИ**", ranking)
        self.assertNotIn("| DN |", ranking)
        self.assertIn("| DN | 141.00 | -47.2% | - | **ПРОДАЙ** | вече не е във възходящ тренд |", text)
        self.assertIn("| ZZ | няма данни |", text)
        held = report(view(rows, [], 5, 10, holdings=["UP"]))
        self.assertIn("| UP | 359.00 | +54.1% | 1 | ДРЪЖ |", held)
        self.assertNotIn("КУПИ", held.split("Правило")[1].split("### Твоите")[0].split("---|\n")[1])

    def test_page_renders_actions_and_escapes_names(self):
        up = analyse([100 + i for i in range(260)], 20, 50)
        down = analyse([400 - i for i in range(260)], 20, 50)
        rows = [dict(up, symbol="UP", name="Up <b>& Co", sector="Tech", uptrend=True),
                dict(down, symbol="DN", name="Down Co", sector="Tech", uptrend=False)]
        html = render(view(rows, [], 5, 10, holdings=["DN", "ZZ"], when="2026-01-01 10:00 UTC"))
        self.assertTrue(html.startswith("<!DOCTYPE html>"))
        self.assertIn("Up &lt;b&gt;&amp; Co", html)
        self.assertNotIn("<b>&", html)
        for word in ("КУПИ", "ПРОДАЙ", "провери ръчно", "+54.1%", "2026-01-01 10:00 UTC", "<polyline"):
            self.assertIn(word, html)
        self.assertIn("празен", render(view(rows, [], 5, 10)))

    def test_decide(self):
        ranked = list("ABCDEFGH")
        self.assertEqual(decide(ranked, [], 3, 5), ([], ["A", "B", "C"], []))
        # D is outside the top 3 but inside the exit rank: keep it, fill the two free slots from the top
        self.assertEqual(decide(ranked, ["D"], 3, 5), ([], ["A", "B"], ["D"]))
        # G fell below the exit rank, Z left the uptrend list entirely: both go
        self.assertEqual(decide(ranked, ["A", "G", "Z"], 3, 5), (["G", "Z"], ["B", "C"], ["A"]))
        self.assertEqual(decide(ranked, ["C", "D", "E"], 3, 5), ([], [], ["C", "D", "E"]))

    def test_momentum(self):
        self.assertIsNone(momentum([1.0] * 200, 20, 50))
        self.assertAlmostEqual(momentum([100 + i for i in range(201)], 20, 50), 300 / 174 - 1)
        self.assertIsNone(momentum([400 - i for i in range(201)], 20, 50))

    def test_rotation_backtest_buys_the_riser_next_open(self):
        days = [dt.date(2020, 1, 1) + dt.timedelta(d) for d in range(260)]
        data = {"UP": {d: (100 + i, 100 + i) for i, d in enumerate(days)},
                "DN": {d: (400 - i, 400 - i) for i, d in enumerate(days)}}
        r = backtest_rotation(days, data, ["UP", "DN"], top=1, exit_rank=1, rebalance=5, fee=0, slippage=0, cash=1000)
        self.assertEqual(r["trades"], 1)  # bought UP once, never DN, never sold
        self.assertEqual(r["curve"][0], (days[200], 1000))  # decision day: still cash
        self.assertAlmostEqual(r["curve"][-1][1], 1000 * 359 / 301)  # filled at day 201's open (301)
        st = stats(r["curve"])
        self.assertAlmostEqual(st["total"], 359 / 301 - 1)
        self.assertEqual(st["max_dd"], 0)
        costly = backtest_rotation(days, data, ["UP", "DN"], top=1, exit_rank=1, rebalance=5, fee=0.01, slippage=0, cash=1000)
        self.assertAlmostEqual(costly["curve"][-1][1], 990 * 359 / 301)
        self.assertAlmostEqual(costly["fees"], 10)

    def test_make_score(self):
        up = [100.0 + i for i in range(WINDOW + 1)]
        self.assertAlmostEqual(make_score("r6")(up), up[-1] / up[-127] - 1)
        self.assertAlmostEqual(make_score("r12_1")(up), up[-22] / up[-253] - 1)
        self.assertGreater(make_score("radj")(up), 0)
        down = up[::-1]
        self.assertIsNone(make_score("r6")(down))
        self.assertLess(make_score("r6", trend=False)(down), 0)

    def test_market_filter_keeps_cash_and_date_range(self):
        days = [dt.date(2020, 1, 1) + dt.timedelta(d) for d in range(260)]
        data = {"UP": {d: (100 + i, 100 + i) for i, d in enumerate(days)},
                "BEAR": {d: (400 - i, 400 - i) for i, d in enumerate(days)}}
        kw = dict(top=1, exit_rank=1, rebalance=5, fee=0, slippage=0, cash=1000)
        off = backtest_rotation(days, data, ["UP"], regime="BEAR", **kw)
        self.assertEqual((off["trades"], off["curve"][-1][1]), (0, 1000))
        on = backtest_rotation(days, data, ["UP"], regime="UP", **kw)
        self.assertEqual(on["trades"], 1)
        part = backtest_rotation(days, data, ["UP"], start=220, end=240, **kw)
        self.assertEqual((part["curve"][0][0], part["curve"][-1][0], len(part["curve"])), (days[220], days[239], 20))

    def test_paper_report_and_state_roundtrip(self):
        import os, tempfile
        a = PaperAccount(cash=1000, fee_rate=0.001, pair="BTC-EUR", started="2026-01-01T00:00:00+00:00",
                         start_price=100.0, start_cash=1000.0)
        a.buy_all(100.0, "2026-01-02T10:00:00+00:00")
        a.last_price, a.last_signal = 110.0, "buy"
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.json")
            a.save(path)
            b = PaperAccount.load(path)
        self.assertEqual((b.pair, b.start_price, len(b.trades)), ("BTC-EUR", 100.0, 1))
        text = paper_report([b, PaperAccount()], "now")
        self.assertIn("| BTC-EUR | 1098.90 EUR | +9.89% | +10.00% |", text)
        self.assertIn("| 2026-01-02 10:00 | BTC-EUR | КУПИ | 100.00 |", text)
        self.assertEqual(text.count("| BTC-EUR |"), 2)  # the never-started account is not listed
        self.assertIn("Още няма сделки.", paper_report([PaperAccount()], "now"))


if __name__ == "__main__":
    unittest.main()
