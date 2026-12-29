"""Real-money trading on Revolut X. Nothing here sends an order unless the caller passes confirm=True.

Endpoints, headers and order bodies follow the official OpenAPI file
(https://developer.revolut.com/docs/api/revolut-x-crypto-exchange.yml, read 2026-12-29).
The signed string follows the official "Authenticate requests" guide. No request has been made
with a real key yet: run `python3 -m revx_bot live-check` (read-only) first.
"""
import base64
import datetime as dt
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import asdict, dataclass, field
from decimal import ROUND_DOWN, Decimal

HOST = "https://revx.revolut.com"
HARD_CAP_EUR = 200.0  # no command-line flag can raise the budget above this; change the code to change it
MIN_ORDER_EUR = 1.0  # the exchange accepts 0.10 EUR, but dust orders are not worth the fee
FINAL = ("filled", "cancelled", "rejected", "replaced")


class LiveError(Exception):
    def __init__(self, message, code=0):
        super().__init__(message)
        self.code = code


def signing_message(timestamp, method, path, query="", body=""):
    """Per the guide: timestamp + METHOD + path (from /api) + query (no '?') + minified body, no separators."""
    return f"{timestamp}{method}{path}{query}{body}"


def normalize_key(text):
    """Rebuild a clean PEM from a pasted key: tolerates lost line breaks, stray spaces and missing BEGIN/END lines."""
    import re
    if "PUBLIC KEY" in text:
        raise LiveError("REVX_PRIVATE_KEY holds the public key; it must be the contents of private.pem")
    if "ENCRYPTED" in text:
        raise LiveError("the private key is password-protected; generate it without a password")
    body = re.sub(r"-----[A-Z ]+-----|\s", "", text)
    if not re.fullmatch(r"[A-Za-z0-9+/]+=*", body):
        raise LiveError("the private key is not PEM text (unexpected characters); paste the whole private.pem")
    if len(body) != 64:  # a PKCS#8 Ed25519 private key is always 48 bytes = 64 base64 characters
        raise LiveError(f"the private key has the wrong length ({len(body)} base64 characters, expected 64); paste the whole private.pem")
    if not base64.b64decode(body).hex().startswith("302e020100300506032b657004220420"):  # PKCS#8 header of an Ed25519 key
        raise LiveError("REVX_PRIVATE_KEY is 64 characters but is not an Ed25519 private key; "
                        "it looks like the API key was pasted there instead of the contents of private.pem")
    return f"-----BEGIN PRIVATE KEY-----\n{body}\n-----END PRIVATE KEY-----\n"


def sign(message, key_pem):
    """Base64 Ed25519 signature made with the openssl CLI (Python's standard library has no Ed25519)."""
    with tempfile.TemporaryDirectory() as d:
        key, msg = os.path.join(d, "key.pem"), os.path.join(d, "msg")
        with open(os.open(key, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
            f.write(normalize_key(key_pem))
        with open(msg, "w") as f:
            f.write(message)
        run = subprocess.run(["openssl", "pkeyutl", "-sign", "-inkey", key, "-rawin", "-in", msg], capture_output=True)
    if run.returncode != 0:
        raise LiveError("could not sign the request with openssl (is the private key a valid Ed25519 PEM?)")
    return base64.b64encode(run.stdout).decode()


class Client:
    """Signed requests. The key never appears in logs or error messages."""

    def __init__(self, api_key, key_pem, signer=sign, opener=urllib.request.urlopen):
        self.api_key, self.key_pem, self.signer, self.opener = api_key, key_pem, signer, opener

    @classmethod
    def from_env(cls, env=os.environ):
        api_key, pem, path = env.get("REVX_API_KEY", ""), env.get("REVX_PRIVATE_KEY", ""), env.get("REVX_PRIVATE_KEY_FILE", "")
        if not pem and path:
            with open(path) as f:
                pem = f.read()
        if not api_key or not pem:
            raise LiveError("set REVX_API_KEY and REVX_PRIVATE_KEY (PEM text) or REVX_PRIVATE_KEY_FILE")
        api_key = api_key.strip()
        if "-----" in api_key or len(api_key) != 64 or not api_key.isalnum():
            raise LiveError("REVX_API_KEY must be the 64-character key shown by Revolut X, not a PEM file")
        normalize_key(pem)  # fail early, with a specific message, before any request is made
        return cls(api_key, pem)

    def request(self, method, path, params=None, body=None):
        path = "/api/1.0" + path
        query = urllib.parse.urlencode(params or {})
        data = json.dumps(body, separators=(",", ":")) if body is not None else ""
        for attempt in range(3):
            ts = str(int(time.time() * 1000))
            headers = {"Accept": "application/json", "X-Revx-API-Key": self.api_key, "X-Revx-Timestamp": ts,
                       "X-Revx-Signature": self.signer(signing_message(ts, method, path, query, data), self.key_pem)}
            if data:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(HOST + path + ("?" + query if query else ""), data=data.encode() or None,
                                         headers=headers, method=method)
            try:
                with self.opener(req, timeout=20) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 2:
                    wait = e.headers.get("Retry-After", "")  # milliseconds on the authenticated API
                    time.sleep(min(int(wait) / 1000 if wait.isdigit() else 5, 30))
                    continue
                try:
                    msg = json.load(e).get("message", "")
                except (ValueError, AttributeError):
                    msg = ""
                raise LiveError(f"{method} {path}: HTTP {e.code} {msg}".strip(), e.code) from None

    def balances(self):
        """{currency: available} for this API key's account."""
        rows = self.request("GET", "/balances")
        rows = rows.get("data", []) if isinstance(rows, dict) else rows
        return {r["currency"]: float(r["available"]) for r in rows}

    def place(self, body):
        return self.request("POST", "/orders", body=body)["data"]

    def order(self, venue_order_id):
        return self.request("GET", f"/orders/{venue_order_id}")["data"]


def _dec(value, step):
    return str(Decimal(str(value)).quantize(Decimal(step), rounding=ROUND_DOWN))


def market_order(pair, side, *, quote_size=None, base_size=None):
    """Body for POST /orders: market buy by EUR amount, or market sell by coin quantity."""
    size = {"quote_size": _dec(quote_size, "0.01")} if quote_size is not None else {"base_size": _dec(base_size, "0.00000001")}
    return {"client_order_id": str(uuid.uuid4()), "symbol": pair, "side": side, "order_configuration": {"market": size}}


@dataclass
class LiveAccount:
    """The slice of the exchange account this bot may use. It never spends more than `cash` or sells more than `qty`."""
    pair: str = ""
    budget: float = 0.0
    cash: float = 0.0
    qty: float = 0.0
    entry_price: float = 0.0
    last_buy_day: str = ""
    pending: dict = field(default_factory=dict)  # order sent but outcome not yet recorded
    trades: list = field(default_factory=list)
    started: str = ""  # first real run: the yardstick for "what if I had simply bought and held"
    start_price: float = 0.0
    last_check: str = ""
    last_price: float = 0.0
    last_signal: str = ""
    stopped_out: bool = False  # sold by the stop-loss: no new buy until the trend has turned down and up again

    def mark(self, now, price, sig):
        """Remember what this run saw, for the public report."""
        if not self.started:
            self.started, self.start_price = now, price
        self.last_check, self.last_price, self.last_signal = now, price, sig or ""

    def save(self, path):
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(asdict(self), f, indent=2)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path, pair, budget):
        if budget <= 0 or budget > HARD_CAP_EUR:
            raise LiveError(f"budget must be between 0 and {HARD_CAP_EUR:.0f} EUR")
        if os.path.exists(path):
            with open(path) as f:
                acct = cls(**json.load(f))
            if acct.pair != pair:
                raise LiveError(f"{path} belongs to {acct.pair}, not {pair}")
            return acct
        return cls(pair=pair, budget=budget, cash=budget)

    def stop_hit(self, price, stop_loss):
        return self.qty > 0 and stop_loss > 0 and price <= self.entry_price * (1 - stop_loss)


def too_early(not_before, today):
    """True while buys are still held back for a pair that starts on a later date (ISO dates compare as text)."""
    return bool(not_before) and today < not_before


def plan(acct, sig, bid, stop_loss, available, today, halted=False):
    """Decide the next order. Returns (order body or None, reason). Pure: no network, no state change."""
    base, quote = acct.pair.split("-")
    stop = acct.stop_hit(bid, stop_loss)
    if acct.qty > 0 and (stop or sig == "sell"):  # selling lowers risk, so it is allowed even when halted
        size = min(acct.qty, available.get(base, 0.0))
        if size <= 0:
            return None, f"want to sell but no {base} is available on the exchange"
        return market_order(acct.pair, "sell", base_size=size), "stop-loss" if stop else "signal"
    if sig == "buy" and acct.qty <= 0:
        if halted:
            return None, "buy signal ignored: kill switch is on"
        if acct.stopped_out:
            return None, "buy signal ignored: waiting for a fresh signal after the stop-loss"
        if acct.last_buy_day == today:
            return None, "buy signal ignored: already bought today"
        # cash starts as the budget and then only changes by this bot's own fills, so profits are reinvested
        # and losses shrink the next buy; it never reaches for other money in the account
        amount = min(acct.cash, HARD_CAP_EUR, available.get(quote, 0.0))
        if amount < MIN_ORDER_EUR:
            return None, f"buy signal ignored: only {amount:.2f} {quote} usable"
        return market_order(acct.pair, "buy", quote_size=amount), "signal"
    return None, "nothing to do"


def settle(acct, client, state_path, reason, polls=10, delay=2.0):
    """Send (or re-send) the pending order and record the result. Re-sending is safe: client_order_id is the idempotency key."""
    body = acct.pending["body"]
    try:
        placed = client.place(body)
    except LiveError as e:
        if e.code == 400:  # the exchange refused the order outright, so nothing is outstanding
            acct.pending = {}
            acct.save(state_path)
        raise
    for _ in range(polls):
        order = client.order(placed["venue_order_id"])
        if order.get("status") in FINAL:
            break
        time.sleep(delay)
    else:
        raise LiveError(f"order {placed['venue_order_id']} still {order.get('status')}; it stays pending and is checked on the next run")
    qty, amount = float(order.get("filled_quantity") or 0), float(order.get("filled_amount") or 0)
    fee, fee_ccy = float(order.get("total_fee") or 0), order.get("fee_currency", "")
    base, quote = acct.pair.split("-")
    if qty > 0:
        price = float(order.get("average_fill_price") or 0) or amount / qty
        if body["side"] == "buy":
            # Revolut X takes the fee of a buy out of the coins received, so we hold less than was filled.
            acct.cash = max(acct.cash - amount - (fee if fee_ccy == quote else 0), 0.0)
            acct.qty += qty - (fee if fee_ccy == base else 0)
            acct.entry_price, acct.last_buy_day = price, acct.pending["day"]
        else:
            acct.cash += amount - (fee if fee_ccy == quote else 0)
            acct.qty = max(acct.qty - qty, 0.0)
            if acct.qty * price < MIN_ORDER_EUR:  # dust too small to sell: the position is closed
                acct.qty = 0.0
            acct.entry_price = acct.entry_price if acct.qty > 0 else 0.0
            acct.stopped_out = reason == "stop-loss" and acct.qty <= 0
        acct.trades.append({"when": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "side": body["side"], "price": price,
                            "qty": qty, "amount": amount, "fee": fee, "fee_currency": fee_ccy,
                            "reason": reason, "order": placed["venue_order_id"], "status": order["status"]})
    acct.pending = {}
    acct.save(state_path)
    return order


class Line(str):
    """A log line with a `public` variant that leaves out amounts, for logs anyone can read."""

    def __new__(cls, text, public):
        line = super().__new__(cls, text)
        line.public = public
        return line


def step(acct, client, state_path, sig, bid, stop_loss, confirm=False, halted=False, today=None):
    """One live decision. Returns a log line. With confirm=False it only says what it would send."""
    today = today or dt.datetime.now(dt.UTC).date().isoformat()
    if acct.pending:
        side = acct.pending["body"]["side"]
        if not confirm:
            return Line(f"DRY RUN: an order is pending from an earlier run ({side}); it would be re-checked",
                        "dry run: a pending order would be re-checked")
        order = settle(acct, client, state_path, acct.pending.get("reason", "signal"))
        return Line(f"pending {side} settled: {order['status']}", f"pending {side} order settled: {order['status']}")
    if acct.stopped_out and sig == "sell":  # the old signal has ended, so the next buy signal is a fresh one
        acct.stopped_out = False
        if confirm:
            acct.save(state_path)
    body, reason = plan(acct, sig, bid, stop_loss, client.balances(), today, halted)
    if body is None:
        return Line(f"signal {sig} -> hold ({reason})", f"signal {sig} -> hold")
    size = body["order_configuration"]["market"]
    if not confirm:
        return Line(f"DRY RUN, nothing sent: would {body['side']} {acct.pair} {size} ({reason})",
                    f"dry run, nothing sent: would {body['side']} ({reason})")
    acct.pending = {"body": body, "reason": reason, "day": today}
    acct.save(state_path)  # written before sending, so a crash cannot lead to a second, different order
    order = settle(acct, client, state_path, reason)
    return Line(f"REAL ORDER {body['side']} {acct.pair} {size} ({reason}): {order['status']}, "
                f"filled {order.get('filled_quantity')} for {order.get('filled_amount')}",
                f"REAL ORDER {body['side']} ({reason}): {order['status']}")
