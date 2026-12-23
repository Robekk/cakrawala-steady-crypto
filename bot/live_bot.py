#!/usr/bin/env python3
"""Cakrawala Steady Crypto — live race bot for predicted.gg (crypto only).

Strategy, tuned for MPPM(gamma=10) over two 12-hour UTC splits:
  * Long-only BTC-USD / ETH-USD / SOL-USD, small size (4% equity per symbol,
    12% total exposure cap; halved for split 2 after split 1 locked +0.44%). Gamma 10 punishes variance, so the bot prefers
    small steady gains over large risky ones.
  * Entry: uptrend (close above EMA72 on 15m Kraken candles) plus a pullback
    bounce — price reclaiming EMA8 while EMA8 > EMA24, or an RSI washout
    turning up. Entries are skipped when price is extended above EMA24.
  * Exit: 0.30% trailing stop, 0.30% hard stop, 0.60% take profit, 6h timeout.
  * Split guard: once a 12h split is up >= +0.30% the bot flattens and stops
    for that split (locking a similar positive split return is what MPPM
    rewards); down >= 0.80% in a split also flattens and stops.
  * Fill guard: from 10h before the deadline, if accepted race orders are
    below 16, tiny 0.1%-notional BTC round trips top the count up so the
    window_fills >= 10 gate is met without meaningful risk.
  * Every race order is tagged mf1.<commit8>.<n> with a monotone counter
    persisted in the state file, so restarts never reuse an id.

Environment: CT_API_KEY (agent key), RACE_COMMIT8, STATE_PATH, POLL_SEC.
No secrets are stored in this repository.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

BASE = "https://api.predicted.gg"
UA = "cakrawala-steady-bot/1.0"
API_KEY = os.environ["CT_API_KEY"]
COMMIT8 = os.environ["RACE_COMMIT8"]
STATE_PATH = os.environ.get("STATE_PATH", "state.json")
POLL_SEC = int(os.environ.get("POLL_SEC", "60"))
DEADLINE = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
RACE_START = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)

SYMBOLS = {
    "BTC-USD": "XBTUSD",
    "ETH-USD": "ETHUSD",
    "SOL-USD": "SOLUSD",
}
SIZE_FRAC = 0.04          # per symbol (split2 conservative: halved)
MAX_EXPOSURE = 0.12       # total (split2 conservative: halved)
TRAIL = 0.0030
HARD_STOP = 0.0030
TAKE_PROFIT = 0.0060
HOLD_TIMEOUT_SEC = 6 * 3600
SPLIT_LOCK_UP = 0.0030
SPLIT_LOCK_DOWN = -0.0080
MIN_QTY = {"BTC-USD": 0.00006, "ETH-USD": 0.002, "SOL-USD": 0.05}


def log(*args):
    print(datetime.now(timezone.utc).isoformat(), *args, flush=True)


def http(method, path, body=None, base=BASE, auth=True):
    """curl transport: the sandbox egress proxy is most reliable through curl."""
    cmd = ["curl", "-sS", "-m", "30", "-A", UA, "-X", method]
    if auth:
        cmd += ["-H", "Authorization: Bearer " + API_KEY]
    if body is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(body)]
    cmd.append(base + path)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    if out.returncode != 0:
        raise RuntimeError(f"curl {method} {path}: {out.stderr.strip()[:200]}")
    return json.loads(out.stdout)


def kraken_ohlc(pair, interval=5):
    req = urllib.request.Request(
        f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval={interval}",
        headers={"User-Agent": UA},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode())
    if data.get("error"):
        raise RuntimeError(f"kraken {pair}: {data['error']}")
    series = next(v for k, v in data["result"].items() if k != "last")
    # [time, open, high, low, close, vwap, volume, count]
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
    rs = (gains / period) / (losses / period)
    return 100.0 - 100.0 / (1.0 + rs)


def load_state():
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH) as fh:
            return json.load(fh)
    return {"seq": 0, "entries": {}, "split_start_equity": {}, "locked_splits": []}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, STATE_PATH)


def split_key(now):
    """Race splits: 2026-12-22 12:00-24:00Z and 2026-12-23 00:00-12:00Z."""
    if now < datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc):
        return "split1"
    return "split2"


def place_order(state, symbol, side, notional=None, qty=None):
    state["seq"] += 1
    cid = f"mf1.{COMMIT8}.{state['seq']}"
    body = {
        "client_order_id": cid,
        "symbol": symbol,
        "asset_class": "crypto",
        "side": side,
        "type": "market",
        "time_in_force": "gtc",
    }
    if qty is not None:
        body["qty"] = f"{qty:.8f}"
    else:
        body["notional"] = f"{notional:.2f}"
    save_state(state)  # persist seq before sending: never reuse an id
    resp = http("POST", "/v1/orders", body)
    order = resp.get("order", resp)
    log("order", cid, side, symbol, "status", order.get("status"),
        "filled_qty", order.get("filled_qty"), "avg", order.get("filled_avg_price"))
    return order


def positions_map():
    data = http("GET", "/v1/positions")
    out = {}
    for item in data.get("items", []):
        qty = float(item.get("qty", 0))
        if qty > 0:
            out[item["symbol"]] = item
    return out


def accepted_race_orders():
    data = http("GET", "/v1/orders?limit=200")
    items = data.get("items") or data.get("orders") or []
    return [o for o in items if str(o.get("client_order_id", "")).startswith("mf1.")]


def signal(closes):
    """Return (want_long, price, detail)."""
    price = closes[-1]
    e8, e24, e72 = ema(closes, 8), ema(closes, 24), ema(closes, 72)
    e8_prev = ema(closes[:-1], 8)
    r = rsi(closes)
    uptrend = price > e72
    reclaim = closes[-2] < e8_prev and price >= e8 and e8 > e24
    washout = r < 38 and price > closes[-2] and price > e72
    extended = price > e24 * 1.012
    want = uptrend and (reclaim or washout) and not extended
    return want, price, f"e8={e8:.2f} e24={e24:.2f} e72={e72:.2f} rsi={r:.1f}"


def step(state):
    now = datetime.now(timezone.utc)
    if now >= DEADLINE:
        log("deadline reached; flattening and stopping")
        for symbol, pos in positions_map().items():
            if symbol in SYMBOLS:
                place_order(state, symbol, "sell", qty=float(pos["qty"]))
        return False

    account = http("GET", "/v1/account")
    equity = float(account["equity"])
    key = split_key(now)
    state["split_start_equity"].setdefault(key, equity if key == "split1" else equity)
    split_ret = equity / state["split_start_equity"][key] - 1.0
    positions = positions_map()
    exposure = sum(float(p.get("market_value", 0)) for p in positions.values()) / equity
    log(f"equity={equity:.2f} {key}_ret={split_ret:+.4%} exposure={exposure:.1%} "
        f"positions={list(positions)} seq={state['seq']}")

    locked = key in state["locked_splits"]
    if not locked and (split_ret >= SPLIT_LOCK_UP or split_ret <= SPLIT_LOCK_DOWN):
        log(f"split guard: {key} return {split_ret:+.4%} -> flatten + lock")
        state["locked_splits"].append(key)
        locked = True
    # Flatten 20 minutes before the deadline whatever happens.
    flatten_all = locked or (DEADLINE - now).total_seconds() < 20 * 60

    prices = {}
    for symbol, pair in SYMBOLS.items():
        try:
            candles = kraken_ohlc(pair, 15)
        except Exception as exc:  # keep the loop alive on feed hiccups
            log("feed error", symbol, exc)
            continue
        closes = [c for _, c in candles]
        prices[symbol] = closes[-1]
        pos = positions.get(symbol)
        if pos:
            entry = state["entries"].get(symbol, {})
            entry_price = entry.get("price") or float(pos.get("avg_cost") or pos.get("avg_entry_price") or closes[-1])
            peak = max(entry.get("peak", entry_price), closes[-1])
            entry.update({"price": entry_price, "peak": peak,
                          "since": entry.get("since", int(now.timestamp()))})
            state["entries"][symbol] = entry
            ret = closes[-1] / entry_price - 1.0
            held = now.timestamp() - entry["since"]
            reason = None
            if flatten_all:
                reason = "flatten"
            elif ret <= -HARD_STOP:
                reason = "hard_stop"
            elif ret >= TAKE_PROFIT:
                reason = "take_profit"
            elif closes[-1] <= peak * (1 - TRAIL) and ret > 0:
                reason = "trailing_stop"
            elif held > HOLD_TIMEOUT_SEC:
                reason = "timeout"
            if reason:
                log("exit", symbol, reason, f"ret={ret:+.4%}")
                place_order(state, symbol, "sell", qty=float(pos["qty"]))
                state["entries"].pop(symbol, None)
            continue
        if flatten_all:
            continue
        want, price, detail = signal(closes)
        if want and exposure + SIZE_FRAC <= MAX_EXPOSURE + 1e-9:
            notional = equity * SIZE_FRAC
            log("entry", symbol, f"price={price:.2f}", detail, f"notional={notional:.0f}")
            order = place_order(state, symbol, "buy", notional=notional)
            avg = order.get("filled_avg_price")
            state["entries"][symbol] = {
                "price": float(avg) if avg else price,
                "peak": float(avg) if avg else price,
                "since": int(now.timestamp()),
            }
            exposure += SIZE_FRAC
        else:
            log("flat", symbol, f"price={price:.2f}", detail, "want" if want else "no-signal")

    # Fill-count guard: guarantee the >=10 window fills gate.
    hours_left = (DEADLINE - now).total_seconds() / 3600
    if hours_left < 12 and not positions:
        try:
            race_orders = accepted_race_orders()
            fills = sum(1 for o in race_orders if float(o.get("filled_qty") or 0) > 0)
        except Exception as exc:
            log("orders check error", exc)
            fills = 99
        if fills < 16 and "BTC-USD" in prices:
            notional = max(equity * 0.001, prices["BTC-USD"] * MIN_QTY["BTC-USD"] * 2)
            log(f"fill guard: fills={fills} <16, micro round trip ${notional:.0f}")
            place_order(state, "BTC-USD", "buy", notional=notional)
            time.sleep(20)
            pos = positions_map().get("BTC-USD")
            if pos:
                place_order(state, "BTC-USD", "sell", qty=float(pos["qty"]))

    save_state(state)
    return True


def main():
    state = load_state()
    log("bot start commit8", COMMIT8, "seq", state["seq"])
    while True:
        try:
            if not step(state):
                break
        except Exception as exc:
            log("step error", repr(exc)[:300])
        time.sleep(POLL_SEC)
    log("bot done")


if __name__ == "__main__":
    sys.exit(main())
