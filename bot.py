#!/usr/bin/env python3
"""Northwind Trend Crypto — live paper-trading bot for predicted.gg.

Long-only momentum / trend-following on a BTC/ETH/SOL basket, sized for
the Make Fun predicted-crypto-race-01 window
(2026-12-22T12:00Z .. 2026-12-23T12:00Z, two 12h UTC splits).

Scoring is MPPM with gamma=10 (annualised), which punishes variance
heavily, so exposure is capped at 55% of equity and cut to cash when
the trend signal is weak.  Standard library only.

Environment:
    CT_API_KEY    Bearer key for https://api.predicted.gg (live mode)
    RACE_COMMIT8  first 8 chars of the entry commit; order tags are
                  mf1.<RACE_COMMIT8>.<n> with a monotonic counter n
    BOT_STATE     path of the persistent state file
                  (default /tmp/northwind_bot_state.json)

Usage:
    python3 bot.py --dry-run   # signal + order plan from live Kraken
                               # data, sends nothing, needs no key
    python3 bot.py             # one live rebalance pass (cron 15 min)
"""

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------

API_BASE = "https://api.predicted.gg"
KRAKEN_OHLC = "https://api.kraken.com/0/public/OHLC?pair={pair}&interval=60"

WINDOW_START = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
WINDOW_MID = datetime(2026, 12, 23, 0, 0, tzinfo=timezone.utc)
WINDOW_END = datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc)
LOCK_FROM = datetime(2026, 12, 23, 11, 0, tzinfo=timezone.utc)
NO_NEW_ORDERS_AFTER = datetime(2026, 12, 23, 11, 45, tzinfo=timezone.utc)

START_EQUITY = 100_000.0
FEE_RATE = 0.001  # 0.1% per side

# symbol -> Kraken pair
SYMBOLS = {
    "BTC-USD": "XBTUSD",
    "ETH-USD": "ETHUSD",
    "SOL-USD": "SOLUSD",
}

# Target weights per regime (fraction of equity).
WEIGHTS_STRONG = {"BTC-USD": 0.30, "ETH-USD": 0.15, "SOL-USD": 0.10}   # 55%
WEIGHTS_NEUTRAL = {"BTC-USD": 0.18, "ETH-USD": 0.08, "SOL-USD": 0.04}  # 30%
WEIGHTS_CASH = {"BTC-USD": 0.0, "ETH-USD": 0.0, "SOL-USD": 0.0}        # 0%

# Keeping a ceiling on total exposure leaves a cash buffer, so a sharp
# reversal hurts less under the variance-heavy score.  The wide band
# below acts as hysteresis: small signal wobbles change nothing, which
# avoids paying fees on trades that merely flip back minutes later.
REBALANCE_BAND = 0.10        # only trade if target shift >= 10% of equity
STOP_LOSS_PCT = -0.012       # flatten + cooldown at -1.2% of split start
TRAIL_ARM_PCT = 0.008        # trailing lock arms above +0.8% peak gain
TRAIL_DRAWDOWN_PCT = 0.005   # ... and fires on 0.5% drawdown from peak
MIN_TRANCHES = 12            # initial entry split into >= 12 tagged orders
MIN_ORDER_USD = 25.0         # ignore dust deltas below this notional


# --------------------------------------------------------------------------
# Small HTTP helpers (stdlib only)
# --------------------------------------------------------------------------

def http_json(url, headers=None, payload=None, timeout=20):
    data = None
    hdrs = {"User-Agent": "northwind-trend-crypto/1.0"}
    if headers:
        hdrs.update(headers)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    # predicted.gg occasionally drops a connection without responding;
    # retrying is safe because every order carries a unique client_order_id
    # and the venue answers a repeated id with the first order.
    last_exc = None
    for attempt in range(5):
        req = urllib.request.Request(url, data=data, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read().decode("utf-8", "replace")
            return json.loads(body) if body.strip() else {}
        except urllib.error.HTTPError:
            raise
        except Exception as exc:  # RemoteDisconnected, URLError, timeout
            last_exc = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"http_json failed after retries: {last_exc}")


def api_get(path, api_key):
    return http_json(API_BASE + path,
                     headers={"Authorization": "Bearer " + api_key})


def api_post(path, api_key, payload):
    return http_json(API_BASE + path,
                     headers={"Authorization": "Bearer " + api_key},
                     payload=payload)


# --------------------------------------------------------------------------
# Market data (Kraken public 1h OHLC; predicted.gg serves no quotes)
# --------------------------------------------------------------------------

def fetch_closes(pair):
    """Return hourly closes, oldest first, from Kraken public OHLC."""
    doc = http_json(KRAKEN_OHLC.format(pair=pair))
    if doc.get("error"):
        raise RuntimeError("Kraken error for %s: %s" % (pair, doc["error"]))
    result = doc.get("result") or {}
    series = None
    for key, value in result.items():
        if key == "last":
            continue
        series = value
        break
    if not series:
        raise RuntimeError("Kraken returned no candles for %s" % pair)
    # candle: [time, open, high, low, close, vwap, volume, count]
    return [float(candle[4]) for candle in series]


def ema(values, period):
    if not values:
        return float("nan")
    k = 2.0 / (period + 1.0)
    acc = values[0]
    for v in values[1:]:
        acc = v * k + acc * (1.0 - k)
    return acc


def pct_return(closes, hours):
    if len(closes) <= hours:
        return 0.0
    base = closes[-1 - hours]
    if base <= 0:
        return 0.0
    return closes[-1] / base - 1.0


def compute_signal():
    """Momentum score for the BTC/ETH/SOL basket from live Kraken data."""
    per_symbol = {}
    for symbol, pair in SYMBOLS.items():
        closes = fetch_closes(pair)
        per_symbol[symbol] = {
            "price": closes[-1],
            "ret_6h": pct_return(closes, 6),
            "ret_24h": pct_return(closes, 24),
            "ema24": ema(closes, 24),
            "candles": len(closes),
        }
    basket_6h = sum(s["ret_6h"] for s in per_symbol.values()) / len(per_symbol)
    basket_24h = sum(s["ret_24h"] for s in per_symbol.values()) / len(per_symbol)
    btc = per_symbol["BTC-USD"]
    btc_above_ema = btc["price"] > btc["ema24"]

    if basket_6h > 0 and btc_above_ema:
        regime, weights = "strong", dict(WEIGHTS_STRONG)
    elif basket_6h > -0.01:
        regime, weights = "neutral", dict(WEIGHTS_NEUTRAL)
    else:
        regime, weights = "weak", dict(WEIGHTS_CASH)

    return {
        "per_symbol": per_symbol,
        "basket_ret_6h": basket_6h,
        "basket_ret_24h": basket_24h,
        "btc_above_ema24": btc_above_ema,
        "regime": regime,
        "target_weights": weights,
        "target_exposure": sum(weights.values()),
    }


# --------------------------------------------------------------------------
# Persistent state (counter, split bookkeeping, peak equity)
# --------------------------------------------------------------------------

def state_path():
    return os.environ.get("BOT_STATE", "/tmp/northwind_bot_state.json")


def load_state():
    path = state_path()
    try:
        with open(path, "r", encoding="utf-8") as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        state = {}
    state.setdefault("counter", 0)
    state.setdefault("split", None)
    state.setdefault("split_start_equity", None)
    state.setdefault("peak_equity", None)
    state.setdefault("cooldown_until_split", None)
    state.setdefault("entered", False)
    return state


def save_state(state):
    path = state_path()
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
        fh.write("\n")


def next_client_order_id(state):
    commit8 = os.environ.get("RACE_COMMIT8", "dryrun00")[:8]
    state["counter"] = int(state.get("counter", 0)) + 1
    return "mf1.%s.%d" % (commit8, state["counter"])


def current_split(now):
    if now < WINDOW_MID:
        return 1
    return 2


# --------------------------------------------------------------------------
# Account / positions parsing (defensive: exact schema is not published)
# --------------------------------------------------------------------------

def _as_float(value, default=None):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def parse_equity(account):
    """Best-effort equity extraction from /v1/account payloads."""
    candidates = []
    if isinstance(account, dict):
        candidates.append(account)
        for key in ("account", "data", "result"):
            if isinstance(account.get(key), dict):
                candidates.append(account[key])
    for node in candidates:
        for key in ("equity", "equity_usd", "balance", "cash",
                    "portfolio_value", "net_liquidation_value", "nav"):
            value = _as_float(node.get(key))
            if value is not None and value > 0:
                return value
    return None


def parse_positions(payload):
    """Return {symbol: qty} from /v1/positions, tolerating schema drift."""
    rows = []
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        for key in ("positions", "data", "result", "items"):
            if isinstance(payload.get(key), list):
                rows = payload[key]
                break
        else:
            # maybe a mapping symbol -> qty / {qty: ...}
            rows = [{"symbol": k, "qty": v} if not isinstance(v, dict)
                    else dict(v, symbol=k)
                    for k, v in payload.items()]
    positions = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = row.get("symbol") or row.get("instrument") or row.get("asset")
        qty = None
        for key in ("qty", "quantity", "amount", "size", "position",
                    "qty_available", "available_qty"):
            qty = _as_float(row.get(key))
            if qty is not None:
                break
        if symbol and qty is not None and qty != 0:
            positions[str(symbol)] = qty
    return positions


# --------------------------------------------------------------------------
# Order planning
# --------------------------------------------------------------------------

def fmt_qty(qty):
    """Decimal string with enough precision, no exponent, no trailing junk."""
    text = ("%.8f" % qty).rstrip("0").rstrip(".")
    return text if text else "0"


def plan_orders(signal, equity, positions, state, now):
    """Return (orders, notes).  Each order: dict(symbol, side, qty, notional).

    Buys on the initial entry are split into >= MIN_TRANCHES tagged
    orders so the >= 10 fills gate is met; the 0.1% fee is proportional,
    so tranching costs nothing extra.  Sells never exceed held quantity;
    a full flatten uses the exact quantity reported by /v1/positions.
    """
    notes = []
    prices = {s: signal["per_symbol"][s]["price"] for s in SYMBOLS}
    weights = signal["target_weights"]

    target_usd = {s: weights[s] * equity for s in SYMBOLS}
    current_usd = {s: positions.get(s, 0.0) * prices[s] for s in SYMBOLS}
    shift = sum(abs(target_usd[s] - current_usd[s]) for s in SYMBOLS) / equity

    orders = []

    def add(symbol, side, qty):
        if qty <= 0:
            return
        orders.append({
            "symbol": symbol,
            "side": side,
            "qty": qty,
            "notional_usd": qty * prices[symbol],
            "est_fee_usd": qty * prices[symbol] * FEE_RATE,
        })

    # --- risk exits first -------------------------------------------------
    flatten_reason = None
    split_start = state.get("split_start_equity") or START_EQUITY
    peak = state.get("peak_equity") or equity
    if equity <= split_start * (1.0 + STOP_LOSS_PCT):
        flatten_reason = "stop_loss"
    elif (peak >= split_start * (1.0 + TRAIL_ARM_PCT)
          and equity <= peak * (1.0 - TRAIL_DRAWDOWN_PCT)):
        flatten_reason = "trailing_lock"
    elif now >= LOCK_FROM and equity > START_EQUITY:
        flatten_reason = "end_of_window_lock"

    if flatten_reason:
        notes.append("flatten: " + flatten_reason)
        for symbol in SYMBOLS:
            held = positions.get(symbol, 0.0)
            if held > 0:
                add(symbol, "sell", held)  # exact held qty, never more
        return orders, notes, flatten_reason

    if now >= NO_NEW_ORDERS_AFTER:
        notes.append("past 11:45Z cutoff: no new orders")
        return orders, notes, None

    if state.get("cooldown_until_split") == current_split(now):
        notes.append("cooldown after stop-loss until next split")
        return orders, notes, None

    # --- hysteresis: skip small rebalances (fee drag) ---------------------
    initial_entry = not state.get("entered") and not positions
    if not initial_entry and shift < REBALANCE_BAND:
        notes.append("target shift %.2f%% of equity < %.0f%% band: hold"
                     % (shift * 100, REBALANCE_BAND * 100))
        return orders, notes, None

    # --- build deltas ------------------------------------------------------
    deltas = []  # (symbol, side, qty)
    for symbol in SYMBOLS:
        delta_usd = target_usd[symbol] - current_usd[symbol]
        if abs(delta_usd) < MIN_ORDER_USD:
            continue
        if delta_usd > 0:
            deltas.append((symbol, "buy", delta_usd / prices[symbol]))
        else:
            held = positions.get(symbol, 0.0)
            sell_qty = min(held, abs(delta_usd) / prices[symbol])
            if weights[symbol] == 0.0:
                sell_qty = held  # full exit: exact held quantity
            deltas.append((symbol, "sell", sell_qty))

    if initial_entry and deltas:
        # Split buys into >= MIN_TRANCHES tagged tranches in total.
        buys = [d for d in deltas if d[1] == "buy"]
        sells = [d for d in deltas if d[1] == "sell"]
        total_buy_usd = sum(q * prices[s] for s, _, q in buys)
        for symbol, side, qty in sells:
            add(symbol, side, qty)
        for symbol, side, qty in buys:
            share = (qty * prices[symbol] / total_buy_usd) if total_buy_usd else 0
            tranches = max(1, int(round(MIN_TRANCHES * share)))
            piece = qty / tranches
            for _ in range(tranches):
                add(symbol, side, piece)
        # Rounding can leave us one short of the tranche floor; top up by
        # splitting the largest buy once more.
        while len(orders) < MIN_TRANCHES and orders:
            biggest = max(range(len(orders)),
                          key=lambda i: orders[i]["notional_usd"])
            half = orders[biggest]["qty"] / 2.0
            orders[biggest]["qty"] = half
            orders[biggest]["notional_usd"] /= 2.0
            orders[biggest]["est_fee_usd"] /= 2.0
            clone = dict(orders[biggest])
            orders.append(clone)
        notes.append("initial entry tranched into %d tagged orders"
                     % len(orders))
    else:
        for symbol, side, qty in deltas:
            add(symbol, side, qty)

    return orders, notes, None


# --------------------------------------------------------------------------
# Live pass
# --------------------------------------------------------------------------

def run_live(signal, now):
    api_key = os.environ.get("CT_API_KEY", "")
    if not api_key:
        raise SystemExit("CT_API_KEY is not set; refusing live mode "
                         "(use --dry-run to preview).")
    if not os.environ.get("RACE_COMMIT8"):
        raise SystemExit("RACE_COMMIT8 is not set; order tags would not "
                         "match the bound commit.")

    account = api_get("/v1/account", api_key)
    positions_payload = api_get("/v1/positions", api_key)
    equity = parse_equity(account)
    if equity is None:
        raise SystemExit("could not read equity from /v1/account: %s"
                         % json.dumps(account)[:500])
    positions = parse_positions(positions_payload)

    state = load_state()
    split = current_split(now)
    if state.get("split") != split:
        state["split"] = split
        state["split_start_equity"] = equity
        state["peak_equity"] = equity
        if state.get("cooldown_until_split") not in (None, split):
            state["cooldown_until_split"] = None
    state["peak_equity"] = max(state.get("peak_equity") or equity, equity)

    orders, notes, flatten_reason = plan_orders(
        signal, equity, positions, state, now)

    sent = []
    for order in orders:
        client_order_id = next_client_order_id(state)
        body = {
            "client_order_id": client_order_id,
            "symbol": order["symbol"],
            "asset_class": "crypto",
            "side": order["side"],
            "qty": fmt_qty(order["qty"]),
            "type": "market",
            "time_in_force": "gtc",
        }
        try:
            resp = api_post("/v1/orders", api_key, body)
            sent.append({"client_order_id": client_order_id,
                         "request": body, "response": resp})
        except Exception as exc:  # keep going; counter already consumed
            sent.append({"client_order_id": client_order_id,
                         "request": body, "error": str(exc)})

    if sent and any("error" not in s for s in sent):
        state["entered"] = True
    if flatten_reason == "stop_loss":
        state["cooldown_until_split"] = split
    save_state(state)

    return {
        "mode": "live",
        "now_utc": now.isoformat(),
        "split": split,
        "equity": equity,
        "positions": positions,
        "signal": signal,
        "notes": notes,
        "orders_sent": sent,
    }


def run_dry(signal, now):
    """Signal + order plan from live Kraken data; sends nothing."""
    equity = START_EQUITY
    positions = {}
    state = load_state()
    state["split_start_equity"] = state.get("split_start_equity") or equity
    state["peak_equity"] = state.get("peak_equity") or equity
    orders, notes, flatten_reason = plan_orders(
        signal, equity, positions, state, now)
    commit8 = os.environ.get("RACE_COMMIT8", "dryrun00")[:8]
    planned = []
    for i, order in enumerate(orders, start=1):
        planned.append({
            "client_order_id_preview":
                "mf1.%s.%d" % (commit8, int(state.get("counter", 0)) + i),
            "symbol": order["symbol"],
            "side": order["side"],
            "qty": fmt_qty(order["qty"]),
            "notional_usd": round(order["notional_usd"], 2),
            "est_fee_usd": round(order["est_fee_usd"], 2),
        })
    return {
        "mode": "dry-run",
        "now_utc": now.isoformat(),
        "assumed_equity": equity,
        "assumed_positions": positions,
        "signal": signal,
        "notes": notes,
        "flatten_reason": flatten_reason,
        "planned_orders": planned,
        "planned_order_count": len(planned),
        "planned_notional_usd": round(
            sum(p["notional_usd"] for p in planned), 2),
        "planned_fee_usd": round(sum(p["est_fee_usd"] for p in planned), 2),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true",
                        help="print signal + order plan, send nothing")
    args = parser.parse_args(argv)

    now = datetime.now(timezone.utc)
    signal = compute_signal()
    report = run_dry(signal, now) if args.dry_run else run_live(signal, now)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
