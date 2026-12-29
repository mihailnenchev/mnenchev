"""Paper portfolio that puts its money into the strongest coins only. Virtual money; no orders are sent."""
import json
import os
from dataclasses import asdict, dataclass, field

from .strategy import market_up, signal


def targets(closes, market_closes, top, lookback, fast=20, slow=50, market_filter=100):
    """Pairs to hold: in an uptrend, while Bitcoin is above its average, ranked by gain over `lookback` candles."""
    if not market_up(market_closes, market_filter):
        return []
    strong = {p: c[-1] / c[-1 - lookback] for p, c in closes.items()
              if len(c) > lookback and signal(c, fast, slow) == "buy"}
    return sorted(strong, key=strong.get, reverse=True)[:top]


def most_traded(candles, n, history, days=30):
    """The n pairs with the highest average daily turnover over the last `days` closed candles and enough history."""
    turnover = {p: sum(c["volume"] * c["close"] for c in cs[-days:]) / days for p, cs in candles.items() if len(cs) > history}
    return sorted((p for p in turnover if turnover[p] > 0), key=turnover.get, reverse=True)[:n]


@dataclass
class Portfolio:
    top: int = 2
    lookback: int = 90
    cash: float = 1000.0
    fee_rate: float = 0.0009
    qty: dict = field(default_factory=dict)  # pair -> coins held
    entry: dict = field(default_factory=dict)  # pair -> price paid
    trades: list = field(default_factory=list)
    started: str = ""
    start_cash: float = 0.0
    start_prices: dict = field(default_factory=dict)  # the yardstick: equal amounts of every coin, simply held
    last_check: str = ""
    last_prices: dict = field(default_factory=dict)
    last_targets: list = field(default_factory=list)
    label: str = ""

    def equity(self, prices):
        return self.cash + sum(q * prices[p] for p, q in self.qty.items())

    def hold_return(self):
        pairs = [p for p in self.start_prices if p in self.last_prices]
        return sum(self.last_prices[p] / self.start_prices[p] for p in pairs) / len(pairs) - 1 if pairs else 0.0

    def step(self, want, bids, asks, now):
        """Sell what is no longer wanted, then give each newcomer an equal share. Returns the actions taken."""
        if not self.started:
            self.started, self.start_cash, self.start_prices = now, self.cash, dict(asks)
        done = []
        for p in [p for p in self.qty if p not in want]:
            q = self.qty.pop(p)
            fee = q * bids[p] * self.fee_rate
            self.cash += q * bids[p] - fee
            self.entry.pop(p, None)
            self.trades.append({"when": now, "pair": p, "side": "sell", "price": bids[p], "qty": q, "fee": fee})
            done.append(f"SELL {p}")
        share = self.equity(bids) / self.top
        for p in [p for p in want if p not in self.qty]:
            spend = min(share, self.cash)
            if spend < 1:
                continue
            fee = spend * self.fee_rate
            self.qty[p], self.entry[p] = (spend - fee) / asks[p], asks[p]
            self.cash -= spend
            self.trades.append({"when": now, "pair": p, "side": "buy", "price": asks[p], "qty": self.qty[p], "fee": fee})
            done.append(f"BUY {p}")
        self.last_check, self.last_prices, self.last_targets = now, dict(bids), list(want)
        return done

    def save(self, path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(asdict(self), f, indent=1)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path, **defaults):
        if not os.path.exists(path):
            return cls(**defaults)
        with open(path) as f:
            return cls(**json.load(f))


def report(portfolios):
    """Markdown (Bulgarian) comparing the portfolios with simply holding all the coins."""
    out = ["### Сравнение: „само най-силните монети“", "",
           "Виртуални портфейли със същото правило за тренд, но парите отиват само в най-силните монети "
           "(по ръст за последните N дни). Повече риск: в тестовете спадовете бяха около 40–55%.", "",
           "„Държане на всички“ е равни дялове от всички монети, които портфейлът е следил при старта.", "",
           "| Портфейл | Стойност | Резултат | Държане на всички | Държи сега | Сделки | Старт |", "|---|---|---|---|---|---|---|"]
    trades = []
    for f in portfolios:
        if not f.started:
            continue
        name = f.label or (f"Най-силните {f.top} ({f.lookback} дни)" if f.top > 1 else f"Най-силната 1 ({f.lookback} дни)")
        eq = f.equity(f.last_prices)
        held = ", ".join(f"{p} (вход {f.entry[p]:.6g})" for p in f.qty) or "в кеш"
        out.append(f"| {name} | {eq:.2f} EUR | {eq / f.start_cash - 1:+.2%} | {f.hold_return():+.2%} | {held} | {len(f.trades)} | {f.started[:10]} |")
        trades += [(t, name) for t in f.trades]
    trades.sort(key=lambda x: x[0]["when"], reverse=True)
    if trades:
        out += ["", "| Кога (UTC) | Портфейл | Двойка | Действие | Цена |", "|---|---|---|---|---|"]
        out += [f"| {t['when'][:16].replace('T', ' ')} | {n} | {t['pair']} | {'КУПИ' if t['side'] == 'buy' else 'ПРОДАЙ'} | {t['price']:.6g} |"
                for t, n in trades[:15]]
    return "\n".join(out)
