"""Simulated account: virtual money only, no orders ever reach the exchange."""
import json
import os
from dataclasses import asdict, dataclass, field


@dataclass
class PaperAccount:
    cash: float = 1000.0
    qty: float = 0.0
    entry_price: float = 0.0
    fee_rate: float = 0.0009  # Revolut X taker fee as listed on its product page
    trades: list = field(default_factory=list)
    pair: str = ""
    started: str = ""  # when the simulation began, and at what price: the buy-and-hold yardstick
    start_price: float = 0.0
    start_cash: float = 0.0
    last_check: str = ""
    last_price: float = 0.0
    last_signal: str = ""

    def buy_all(self, price, when):
        if self.cash <= 0:
            return False
        fee = self.cash * self.fee_rate
        self.qty = (self.cash - fee) / price
        self.trades.append({"when": when, "side": "buy", "price": price, "qty": self.qty, "fee": fee})
        self.cash, self.entry_price = 0.0, price
        return True

    def sell_all(self, price, when, reason="signal"):
        if self.qty <= 0:
            return False
        gross = self.qty * price
        fee = gross * self.fee_rate
        self.trades.append(
            {"when": when, "side": "sell", "price": price, "qty": self.qty, "fee": fee, "reason": reason}
        )
        self.cash, self.qty, self.entry_price = gross - fee, 0.0, 0.0
        return True

    def stop_hit(self, price, stop_loss):
        return self.qty > 0 and stop_loss > 0 and price <= self.entry_price * (1 - stop_loss)

    def equity(self, price):
        return self.cash + self.qty * price

    def save(self, path):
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
