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
