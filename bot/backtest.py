#!/usr/bin/env python3
"""Local backtest of the live strategy on Kraken public OHLC.

Simulates the same rules as live_bot.py (uptrend pullback-bounce entries,
trailing/hard stop, take profit, 6h timeout, split lock) over the most
recent candles, in 12-hour split blocks, and reports the MPPM(gamma=10)
proxy across splits. A 0.04% cost per fill is charged conservatively.
"""
import json
import math
import urllib.request

PAIRS = {"BTC-USD": "XBTUSD", "ETH-USD": "ETHUSD", "SOL-USD": "SOLUSD"}
SIZE = 0.08
FEE = 0.0004
UA = "cakrawala-steady-bot/1.0"


def ohlc(pair, interval):
    req = urllib.request.Request(
        f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval={interval}",
        headers={"User-Agent": UA},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode())
    series = next(v for k, v in data["result"].items() if k != "last")
    return [(int(c[0]), float(c[4])) for c in series]


def ema(values, span):
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def rsi(closes, period=14):
    if len(closes) <= period:
        return 50.0
    gains = losses = 0.0
    for i in range(-period, 0):
        diff = closes[i] - closes[i - 1]
        gains += max(diff, 0.0)
        losses += max(-diff, 0.0)
    if losses == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + (gains / period) / (losses / period))


def run(interval, split_hours=12):
    data = {sym: ohlc(pair, interval) for sym, pair in PAIRS.items()}
    stamps = sorted(set.intersection(*[{t for t, _ in v} for v in data.values()]))
    closes = {sym: dict(v) for sym, v in data.items()}
    bars_per_split = split_hours * 60 // interval
    equity = 100000.0
    peak_equity = equity
    max_dd = 0.0
    positions = {}   # sym -> dict(entry, peak, since_idx, notional)
    trades = 0
    split_returns = []
    split_start = equity
    locked = False
    warm = 90
    for idx in range(warm, len(stamps)):
        t = stamps[idx]
        # mark to market
        mtm = equity + sum(
            p["notional"] * (closes[s][t] / p["entry"] - 1.0)
            for s, p in positions.items()
        )
        peak_equity = max(peak_equity, mtm)
        max_dd = max(max_dd, 1.0 - mtm / peak_equity)
        if (idx - warm) % bars_per_split == 0 and idx > warm:
            split_returns.append(mtm / split_start - 1.0)
            split_start = mtm
            locked = False
        split_ret = mtm / split_start - 1.0
        if split_ret >= 0.0030 or split_ret <= -0.0080:
            locked = True
        for sym in PAIRS:
            hist = [closes[sym][stamps[j]] for j in range(max(0, idx - 200), idx + 1)]
            price = hist[-1]
            pos = positions.get(sym)
            if pos:
                pos["peak"] = max(pos["peak"], price)
                ret = price / pos["entry"] - 1.0
                held_hours = (idx - pos["since"]) * interval / 60
                exit_now = (
                    locked
                    or ret <= -0.0040
                    or ret >= 0.0090
                    or (price <= pos["peak"] * (1 - 0.0045) and ret > 0)
                    or held_hours > 6
                )
                if exit_now:
                    equity += pos["notional"] * (ret - 2 * FEE)
                    trades += 1
                    del positions[sym]
                continue
            if locked or len(positions) >= 3:
                continue
            e8, e24, e72 = ema(hist, 8), ema(hist, 24), ema(hist, 72)
            e8_prev = ema(hist[:-1], 8)
            reclaim = hist[-2] < e8_prev and price >= e8 and e8 > e24
            washout = rsi(hist) < 38 and price > hist[-2] and price > e72
            if price > e72 and (reclaim or washout) and price <= e24 * 1.012:
                positions[sym] = {
                    "entry": price, "peak": price, "since": idx,
                    "notional": equity * SIZE,
                }
    final = equity + sum(
        p["notional"] * (closes[s][stamps[-1]] / p["entry"] - 1.0 - 2 * FEE)
        for s, p in positions.items()
    )
    split_returns.append(final / split_start - 1.0)
    # MPPM gamma=10 proxy: annualized certainty-equivalent excess return.
    gamma = 10.0
    periods_per_year = 365 * 24 / split_hours
    if split_returns:
        mean_u = sum((1.0 + r) ** (1.0 - gamma) for r in split_returns) / len(split_returns)
        ce = mean_u ** (1.0 / (1.0 - gamma)) - 1.0
        mppm = ce * periods_per_year
    else:
        mppm = 0.0
    print(
        f"interval={interval}m bars={len(stamps)} trades={trades} "
        f"return={final / 100000 - 1:+.4%} maxDD={max_dd:.4%} "
        f"splits={len(split_returns)} "
        f"split_rets={[f'{r:+.3%}' for r in split_returns]} "
        f"MPPM_proxy={mppm:+.3f}"
    )
    return final / 100000 - 1, max_dd, trades, mppm


if __name__ == "__main__":
    run(5)
    run(15)
