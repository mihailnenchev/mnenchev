"""Moving-average trend strategy: hold while the fast average is above the slow one."""


def sma(values, n):
    return sum(values[-n:]) / n


def signal(closes, fast, slow):
    """'buy', 'sell' or None (not enough data / averages equal)."""
    if len(closes) < slow:
        return None
    f, s = sma(closes, fast), sma(closes, slow)
    if f > s:
        return "buy"
    if f < s:
        return "sell"
    return None


def market_up(closes, n):
    """Market filter: True when it is off (n == 0) or the last close is above its n-bar average."""
    return n <= 0 or (len(closes) >= n and closes[-1] > sma(closes, n))


def filtered(sig, market_closes, n):
    """Turn a 'buy' into 'sell' while the wider market (Bitcoin) is below its n-bar average."""
    return "sell" if sig == "buy" and not market_up(market_closes, n) else sig
