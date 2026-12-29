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

    def test_strongest_portfolio_rotates_into_the_leaders(self):
        from revx_bot.strongest import Portfolio, report, targets
        up = lambda rate: [100 * rate ** i for i in range(120)]
        closes = {"A-EUR": up(1.01), "B-EUR": up(1.02), "C-EUR": up(1.03), "D-EUR": up(0.99)}
        self.assertEqual(targets(closes, up(1.01), 2, 90), ["C-EUR", "B-EUR"])  # ranked by gain, downtrend D left out
        self.assertEqual(targets(closes, up(0.99), 2, 90), [])  # Bitcoin below its average: all cash
        self.assertEqual(targets({"A-EUR": up(1.01)[:60]}, up(1.01), 2, 90), [])  # too little history to rank
        px = {p: 10.0 for p in closes}
        f = Portfolio(top=2, cash=1000.0, fee_rate=0.001)
        self.assertEqual(f.step(["C-EUR", "B-EUR"], px, px, "t1"), ["BUY C-EUR", "BUY B-EUR"])
        self.assertAlmostEqual(f.qty["C-EUR"], 49.95)
        self.assertAlmostEqual(f.cash, 0.0)
        px2 = dict(px, **{"C-EUR": 20.0})
        self.assertEqual(f.step(["C-EUR", "A-EUR"], px2, px2, "t2"), ["SELL B-EUR", "BUY A-EUR"])  # winner is kept, not trimmed
        self.assertAlmostEqual(f.cash, 0.0)
        self.assertAlmostEqual(f.qty["A-EUR"], 499.0005 * 0.999 / 10)
        self.assertEqual(f.step([], px2, px2, "t3"), ["SELL C-EUR", "SELL A-EUR"])
        self.assertEqual(f.qty, {})
        from revx_bot.strongest import most_traded
        bars = lambda n, vol: [{"close": 10.0, "volume": vol}] * n
        self.assertEqual(most_traded({"A": bars(120, 5), "B": bars(120, 9), "C": bars(120, 1), "NEW": bars(40, 99), "DEAD": bars(120, 0)},
                                     2, history=100), ["B", "A"])  # too-young and untraded coins are left out
        self.assertIn("| Широк | 1000.00 EUR |", report([Portfolio(label="Широк", started="t0", start_cash=1000.0)]))
        text = report([f, Portfolio()])
        self.assertIn("| Най-силните 2 (90 дни) | 1496.00 EUR | +49.60% | +25.00% | в кеш | 6 | t1 |", text)

    def test_market_filter(self):
        from revx_bot.strategy import filtered, market_up
        self.assertTrue(market_up([1, 2, 3], 0))  # off
        self.assertFalse(market_up([1, 2, 3], 5))  # not enough history: stay out
        self.assertTrue(market_up([1, 1, 1, 2], 4))
        self.assertFalse(market_up([2, 2, 2, 1], 4))
        self.assertEqual(filtered("buy", [2, 2, 2, 1], 4), "sell")
        self.assertEqual(filtered("buy", [1, 1, 1, 2], 4), "buy")
        self.assertEqual(filtered("sell", [1, 1, 1, 2], 4), "sell")
        self.assertIsNone(filtered(None, [2, 2, 2, 1], 4))
        rising = [{"start": i, "open": 100 + i, "close": 101 + i, "high": 0, "low": 0, "volume": 0} for i in range(30)]
        free = backtest(rising, 2, 3)
        blocked = backtest(rising, 2, 3, allow=[False] * 30)
        self.assertGreater(free["trades"], 0)
        self.assertEqual((blocked["trades"], blocked["final"]), (0, 1000.0))


class FakeClient:
    """Stands in for the exchange: fills every market order completely at `price`."""

    def __init__(self, available, price=100.0, status="filled"):
        self.available, self.price, self.status, self.sent, self.coin_fee = available, price, status, [], 0.0

    def balances(self):
        return dict(self.available)

    def place(self, body):
        if body not in self.sent:
            self.sent.append(body)
        return {"venue_order_id": "v-" + body["client_order_id"], "client_order_id": body["client_order_id"], "state": "new"}

    def order(self, venue_order_id):
        body = next(b for b in self.sent if venue_order_id.endswith(b["client_order_id"]))
        size = body["order_configuration"]["market"]
        amount = float(size["quote_size"]) if "quote_size" in size else float(size["base_size"]) * self.price
        fee = {"total_fee": "0.10", "fee_currency": "EUR"}
        if self.coin_fee and body["side"] == "buy":  # what the real exchange does: the buy fee comes out of the coins
            fee = {"total_fee": str(self.coin_fee), "fee_currency": body["symbol"].split("-")[0]}
        return {"status": self.status, "side": body["side"], "filled_quantity": str(amount / self.price),
                "filled_amount": str(amount), "average_fill_price": str(self.price), **fee}


class LiveTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = self.dir.name + "/live.json"

    def test_signature_verifies_with_openssl(self):
        import base64, json, shutil, subprocess
        from revx_bot.live import LiveError, sign, signing_message
        if not shutil.which("openssl"):
            self.skipTest("openssl not installed")
        d = self.dir.name
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", d + "/k.pem"], check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", d + "/k.pem", "-pubout", "-out", d + "/p.pem"], check=True, capture_output=True)
        msg = signing_message("1700000000000", "POST", "/api/1.0/orders", "", '{"a":1}')
        self.assertEqual(msg, '1700000000000POST/api/1.0/orders{"a":1}')
        # the example message from Revolut's "Authenticate requests" guide
        body = {"client_order_id": "3b364427-1f4f-4f66-9935-86b6fb115d26", "symbol": "BTC-USD", "side": "buy",
                "order_configuration": {"limit": {"base_size": "0.1", "price": "90000.1"}}}
        self.assertEqual(
            signing_message("1765360896219", "POST", "/api/1.0/orders", "", json.dumps(body, separators=(",", ":"))),
            '1765360896219POST/api/1.0/orders{"client_order_id":"3b364427-1f4f-4f66-9935-86b6fb115d26","symbol":"BTC-USD",'
            '"side":"buy","order_configuration":{"limit":{"base_size":"0.1","price":"90000.1"}}}')
        self.assertEqual(signing_message("1", "GET", "/api/1.0/orders/active", "limit=10"), "1GET/api/1.0/orders/activelimit=10")
        with open(d + "/m", "w") as f:
            f.write(msg)
        with open(d + "/k.pem") as f:
            key = f.read()
        with open(d + "/s", "wb") as f:
            f.write(base64.b64decode(sign(msg, key)))
        lines = key.strip().split("\n")
        for pasted in (" ".join(lines), "\n\n  " + key.replace("\n", "\r\n"), lines[1], "".join(lines)):
            self.assertEqual(sign(msg, pasted), sign(msg, key))  # Ed25519 is deterministic
        with open(d + "/p.pem") as f:
            public = f.read()
        from revx_bot.live import Client
        api = "A1" * 32
        self.assertEqual(Client.from_env({"REVX_API_KEY": api + "\n", "REVX_PRIVATE_KEY": key}).api_key, api)
        for env, text in (({"REVX_API_KEY": key, "REVX_PRIVATE_KEY": key}, "REVX_API_KEY must be"),
                          ({"REVX_API_KEY": api, "REVX_PRIVATE_KEY": api}, "looks like the API key")):
            with self.assertRaises(LiveError) as err:
                Client.from_env(env)
            self.assertIn(text, str(err.exception))
        for bad, text in ((public, "public key"), (lines[1][:40], "wrong length"), ("not a key!", "not PEM"),
                          (api, "looks like the API key")):
            with self.assertRaises(LiveError) as err:
                sign(msg, bad)
            self.assertIn(text, str(err.exception))
            self.assertNotIn(lines[1][:20], str(err.exception))
        ok = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", d + "/p.pem", "-rawin", "-in", d + "/m",
                             "-sigfile", d + "/s"], capture_output=True)
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)

    def test_client_sends_signed_headers_and_hides_nothing_in_url(self):
        import io, json
        from revx_bot.live import Client
        seen = []

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout):
            seen.append(req)
            return Resp(json.dumps({"data": {"venue_order_id": "v", "state": "new"}}).encode())

        c = Client("KEY", "PEM", signer=lambda m, k: "SIG:" + m, opener=opener)
        c.place({"x": 1})
        r = seen[0]
        self.assertEqual((r.get_method(), r.full_url, r.data), ("POST", "https://revx.revolut.com/api/1.0/orders", b'{"x":1}'))
        self.assertEqual(r.get_header("X-revx-api-key"), "KEY")
        self.assertEqual(r.get_header("X-revx-signature"), "SIG:" + r.get_header("X-revx-timestamp") + 'POST/api/1.0/orders{"x":1}')

    def test_dry_run_sends_nothing_and_changes_nothing(self):
        from revx_bot.live import LiveAccount, step
        acct, client = LiveAccount.load(self.path, "BTC-EUR", 200), FakeClient({"EUR": 5000})
        line = step(acct, client, self.path, "buy", 100.0, 0.1)
        self.assertIn("DRY RUN", line)
        self.assertIn("'quote_size': '200.00'", line)
        self.assertNotIn("200", line.public)  # the public variant of a line never shows amounts
        self.assertEqual((client.sent, acct.cash, acct.qty), ([], 200, 0))

    def test_budget_caps_the_buy_and_one_buy_per_day(self):
        from revx_bot.live import LiveAccount, LiveError, step
        with self.assertRaises(LiveError):
            LiveAccount.load(self.path, "BTC-EUR", 201)
        acct, client = LiveAccount.load(self.path, "BTC-EUR", 200), FakeClient({"EUR": 5000, "BTC": 0})
        line = step(acct, client, self.path, "buy", 100.0, 0.1, confirm=True, today="2026-01-01")
        self.assertIn("REAL ORDER buy", line)
        self.assertEqual(line.public, "REAL ORDER buy (signal): filled")
        self.assertEqual(client.sent[0]["order_configuration"], {"market": {"quote_size": "200.00"}})
        self.assertEqual((acct.cash, acct.qty, acct.entry_price, acct.pending), (0.0, 2.0, 100.0, {}))
        self.assertEqual(LiveAccount.load(self.path, "BTC-EUR", 200).qty, 2.0)  # state survives a restart
        client.available["BTC"] = 1.5  # the exchange holds less than we think: sell only that
        self.assertIn("REAL ORDER sell", step(acct, client, self.path, "sell", 100.0, 0.1, confirm=True, today="2026-01-01"))
        self.assertEqual(client.sent[1]["order_configuration"], {"market": {"base_size": "1.50000000"}})
        self.assertAlmostEqual(acct.cash, 149.90)
        acct.qty = 0.0
        self.assertIn("already bought today", step(acct, client, self.path, "buy", 100.0, 0.1, confirm=True, today="2026-01-01"))
        self.assertEqual(len(client.sent), 2)

    def test_profit_is_reinvested_and_a_loss_shrinks_the_next_buy(self):
        from revx_bot.live import LiveAccount, step
        acct, client = LiveAccount.load(self.path, "BTC-EUR", 50), FakeClient({"EUR": 5000, "BTC": 9})
        step(acct, client, self.path, "buy", 100.0, 0, confirm=True, today="2026-01-01")
        client.price = 150.0
        step(acct, client, self.path, "sell", 150.0, 0, confirm=True, today="2026-01-05")
        self.assertAlmostEqual(acct.cash, 74.90)  # 0.5 coins sold at 150, less the 0.10 fee
        step(acct, client, self.path, "buy", 150.0, 0, confirm=True, today="2026-01-09")
        self.assertEqual(client.sent[-1]["order_configuration"], {"market": {"quote_size": "74.90"}})  # more than the 50 budget
        client.price = 75.0
        step(acct, client, self.path, "sell", 75.0, 0, confirm=True, today="2026-01-12")
        step(acct, client, self.path, "buy", 75.0, 0, confirm=True, today="2026-01-15")
        self.assertEqual(client.sent[-1]["order_configuration"], {"market": {"quote_size": "37.34"}})  # after a loss: less
        acct.cash, acct.qty = 950.0, 0.0
        step(acct, client, self.path, "buy", 75.0, 0, confirm=True, today="2026-01-20")
        self.assertEqual(client.sent[-1]["order_configuration"], {"market": {"quote_size": "200.00"}})  # hard cap per order

    def test_buys_wait_for_the_start_date(self):
        from revx_bot.live import LiveAccount, step, too_early
        self.assertEqual([too_early("2027-01-02", d) for d in ("2026-12-29", "2027-01-01", "2027-01-02", "2027-02-01")],
                         [True, True, False, False])
        self.assertFalse(too_early("", "2026-12-29"))
        acct, client = LiveAccount.load(self.path, "HYPE-EUR", 25), FakeClient({"EUR": 500, "HYPE": 0})
        self.assertIn("hold", step(acct, client, self.path, "buy", 60.0, 0, confirm=True, halted=too_early("2027-01-02", "2026-12-30")))
        self.assertEqual(client.sent, [])
        self.assertIn("REAL ORDER buy", step(acct, client, self.path, "buy", 60.0, 0, confirm=True, halted=too_early("2027-01-02", "2027-01-02")))
        self.assertEqual(client.sent[0]["order_configuration"], {"market": {"quote_size": "25.00"}})

    def test_kill_switch_blocks_buys_but_not_the_stop_loss(self):
        from revx_bot.live import LiveAccount, step
        acct, client = LiveAccount.load(self.path, "ETH-EUR", 50), FakeClient({"EUR": 20, "ETH": 1})
        self.assertIn("kill switch", step(acct, client, self.path, "buy", 100.0, 0.1, confirm=True, halted=True))
        self.assertEqual(client.sent, [])
        acct.qty, acct.entry_price = 0.2, 100.0
        self.assertIn("stop-loss", step(acct, client, self.path, None, 89.0, 0.1, confirm=True, halted=True))
        self.assertEqual(client.sent[0]["side"], "sell")

    def test_after_a_stop_loss_it_waits_for_a_fresh_signal(self):
        from revx_bot.live import LiveAccount, step
        acct, client = LiveAccount.load(self.path, "HYPE-EUR", 25), FakeClient({"EUR": 25, "HYPE": 1}, price=84.0)
        acct.qty, acct.entry_price, acct.cash = 0.25, 100.0, 0.0
        self.assertIn("stop-loss", step(acct, client, self.path, "buy", 84.0, 0.15, confirm=True, today="2027-01-01"))
        self.assertTrue(LiveAccount.load(self.path, "HYPE-EUR", 25).stopped_out)  # survives a restart
        # the same buy signal is still on the next day: no new buy
        self.assertIn("fresh signal", step(acct, client, self.path, "buy", 84.0, 0.15, confirm=True, today="2027-01-02"))
        self.assertEqual(len(client.sent), 1)
        # the trend turns down, then up again: now it may buy
        self.assertIn("hold", step(acct, client, self.path, "sell", 80.0, 0.15, confirm=True, today="2027-01-03"))
        self.assertFalse(acct.stopped_out)
        self.assertIn("REAL ORDER buy", step(acct, client, self.path, "buy", 84.0, 0.15, confirm=True, today="2027-01-04"))

    def test_a_signal_sale_does_not_block_the_next_buy(self):
        from revx_bot.live import LiveAccount, step
        acct, client = LiveAccount.load(self.path, "ETH-EUR", 50), FakeClient({"EUR": 50, "ETH": 1})
        acct.qty, acct.entry_price, acct.cash = 0.2, 100.0, 0.0
        self.assertIn("REAL ORDER sell", step(acct, client, self.path, "sell", 100.0, 0.15, confirm=True, today="2027-01-01"))
        self.assertFalse(acct.stopped_out)
        self.assertIn("REAL ORDER buy", step(acct, client, self.path, "buy", 100.0, 0.15, confirm=True, today="2027-01-02"))

    def test_buy_fee_in_coins_leaves_no_phantom_position(self):
        # Seen in the first real 5 EUR trade: filled 0.00011015 BTC, fee 1e-07 BTC, only 0.00011005 sellable.
        from revx_bot.live import LiveAccount, step
        acct, client = LiveAccount.load(self.path, "BTC-EUR", 100), FakeClient({"EUR": 100, "BTC": 0})
        client.coin_fee = 0.001
        step(acct, client, self.path, "buy", 100.0, 0, confirm=True, today="2026-01-01")
        self.assertAlmostEqual(acct.qty, 0.999)
        client.available["BTC"] = 0.99  # the exchange rounds: slightly less than we hold is sellable
        step(acct, client, self.path, "sell", 100.0, 0, confirm=True, today="2026-01-05")
        self.assertEqual((acct.qty, acct.entry_price), (0.0, 0.0))  # 0.009 coins = 0.90 EUR of dust is written off
        client.available["EUR"] = 98.9
        self.assertIn("REAL ORDER buy", step(acct, client, self.path, "buy", 100.0, 0, confirm=True, today="2026-01-09"))

    def test_live_report_shows_percentages_and_no_amounts(self):
        from revx_bot.__main__ import live_report
        from revx_bot.live import LiveAccount, step
        acct, client = LiveAccount.load(self.path, "BTC-EUR", 77), FakeClient({"EUR": 500, "BTC": 0})
        acct.mark("2026-01-01T00:00:00+00:00", 100.0, "buy")
        step(acct, client, self.path, "buy", 100.0, 0, confirm=True, today="2026-01-01")
        acct.mark("2026-02-01T00:00:00+00:00", 110.0, "buy")
        idle = LiveAccount(pair="ETH-EUR", budget=77, cash=77)
        idle.mark("2026-01-01T00:00:00+00:00", 50.0, "sell")
        idle.mark("2026-02-01T00:00:00+00:00", 40.0, "sell")
        text = live_report([acct, idle], "now")
        self.assertIn("| BTC-EUR | +10.00% | +10.00% | държи (вход 100) | buy | 1 |", text)
        self.assertIn("| ETH-EUR | +0.00% | -20.00% | в кеш | sell | 0 |", text)
        self.assertIn("| **Общо** | **+5.00%** | **-5.00%** |", text)
        self.assertIn("| BTC-EUR | КУПИ | 100 | сигнал |", text)
        for secret in ("77", "0.769", "76.9", "84.5"):  # budget, quantity, amount, equity
            self.assertNotIn(secret, text)

    def test_small_balance_and_pending_order_replay(self):
        from revx_bot.live import LiveAccount, LiveError, step
        acct, client = LiveAccount.load(self.path, "BTC-EUR", 200), FakeClient({"EUR": 0.5})
        self.assertIn("only 0.50 EUR usable", step(acct, client, self.path, "buy", 100.0, 0.1, confirm=True))
        client = FakeClient({"EUR": 30}, status="new")  # order never reaches a final state
        import revx_bot.live as live
        real_sleep, live.time.sleep = live.time.sleep, lambda s: None
        self.addCleanup(setattr, live.time, "sleep", real_sleep)
        with self.assertRaises(LiveError):
            step(acct, client, self.path, "buy", 100.0, 0.1, confirm=True, today="2026-01-02")
        again = LiveAccount.load(self.path, "BTC-EUR", 200)
        self.assertEqual(again.pending["body"], client.sent[0])
        client.status = "filled"
        self.assertIn("settled: filled", step(again, client, self.path, None, 100.0, 0.1, confirm=True))
        self.assertEqual(len(client.sent), 1)  # the same order was re-sent, not a new one
        self.assertEqual((again.qty, again.last_buy_day, again.pending), (0.3, "2026-01-02", {}))


if __name__ == "__main__":
    unittest.main()
