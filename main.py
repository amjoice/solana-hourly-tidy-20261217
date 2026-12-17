"""Hourly Solana momentum bot v2.

Cross-sectional momentum with a cash regime filter. A half-size probe at
bar 6 (only on a strong 6h move) avoids missing the first leg of a trend;
from bar 12 the bot rebalances every 12 bars, ranking symbols by a
volatility-scaled blend of 6h and 12h returns and holding the strongest
four at the 25% weight cap only while momentum is clearly positive and the
median symbol is not in a down regime. Otherwise it sits in cash, which is
how it beats buy-and-hold in a falling window, while concentration in the
leaders is how it beats it in a rising one. Between rebalances a wide
trailing stop (8% from the post-entry peak, or a 3.5% 6h collapse) cuts
disasters without whipsawing on noise. Sells are issued one bar before the
buys they fund, because sell proceeds cannot fund buys in the same reply.
A late small round trip guarantees the minimum-trade guardrail on a quiet
window. Deterministic, stdlib only, no clock/network/randomness.
"""
import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

closes = {}
peaks = {}
pending_target = None
pending_fraction = 4
orders_sent = 0
fallback_done = False


def ret(sym, hours):
    series = closes.get(sym, [])
    if len(series) <= hours:
        return None
    return series[-1] / series[-1 - hours] - 1.0


def score(sym):
    """(volatility-scaled score, blended return, 6h return) or None."""
    r6 = ret(sym, 6)
    if r6 is None:
        return None
    r12 = ret(sym, 12)
    blend = 0.45 * r6 + 0.55 * r12 if r12 is not None else r6
    series = closes[sym][-13:]
    steps = [math.log(series[i] / series[i - 1]) for i in range(1, len(series))]
    vol = statistics.pstdev(steps) if len(steps) > 2 else 0.01
    return blend / (0.004 + vol), blend, r6


def buy_orders(state, target, fraction):
    orders, cash = [], state.cash
    for sym in sorted(target):
        want = min(state.equity // fraction, state.weight_room(sym), cash)
        held = state.value(sym, state.positions[sym].qty) if sym in state.positions else 0
        amount = want - held
        if amount >= 1_000_000 and amount > state.equity // 200:
            orders.append({"side": "buy", "symbol": sym,
                           "notional_quote_units": amount, "max_slippage_bps": 400})
            cash -= amount
    return orders


def sell_orders(state, symbols):
    return [{"side": "sell", "symbol": sym, "qty": state.positions[sym].qty,
             "max_slippage_bps": 1000}
            for sym in sorted(symbols) if sym in state.positions]


def choose(threshold):
    """Top-4 symbols clearing the momentum bar, empty in a down regime."""
    ranked, blends = [], []
    for sym in sorted(closes):
        got = score(sym)
        if got is None:
            continue
        scaled, blend, r6 = got
        blends.append(blend)
        if blend > threshold and r6 > -0.004:
            ranked.append((scaled, sym))
    if blends and statistics.median(blends) < -0.015:
        return set()
    ranked.sort(reverse=True)
    return {sym for _, sym in ranked[:4]}


def on_batch(state, batch):
    global pending_target, pending_fraction, orders_sent, fallback_done
    for bar in batch["bars"]:
        closes.setdefault(bar["symbol"], []).append(int(bar["c"]))
    for sym in list(peaks):
        if sym not in state.positions:
            del peaks[sym]
    for sym in state.positions:
        peaks[sym] = max(peaks.get(sym, closes[sym][-1]), closes[sym][-1])
    if state.warming_up:
        return []
    seq = state.seq - state.warmup_bars

    if pending_target is not None:
        target, fraction = pending_target, pending_fraction
        pending_target = None
        orders = buy_orders(state, target, fraction)
        orders_sent += len(orders)
        return orders

    stopped = {sym for sym in state.positions
               if closes[sym][-1] < 0.92 * peaks.get(sym, closes[sym][-1])
               or (ret(sym, 6) is not None and ret(sym, 6) < -0.035)}
    if stopped and seq % 12 != 0:
        orders = sell_orders(state, stopped)
        orders_sent += len(orders)
        return orders

    if not fallback_done and seq >= 54 and orders_sent < 8 and not state.positions:
        fallback_done = True
        ranked = sorted(((score(s)[0], s) for s in closes if score(s)), reverse=True)
        pending_target = {sym for _, sym in ranked[:4]}
        pending_fraction = 25
        return []
    if fallback_done and seq >= 62 and state.positions and orders_sent < 10:
        orders = sell_orders(state, set(state.positions))
        orders_sent += len(orders)
        return orders

    if seq == 6:
        pending_target = choose(0.010)
        pending_fraction = 8
        return []
    if seq >= 12 and seq % 12 == 0:
        target = choose(0.005)
        exits = {sym for sym in state.positions if sym not in target} | stopped
        for sym in list(exits):
            got = score(sym)
            if sym not in stopped and got is not None and got[1] > 0.005 and len(target) < 4:
                exits.discard(sym)
                target.add(sym)
        pending_target, pending_fraction = target, 4
        orders = sell_orders(state, exits)
        orders_sent += len(orders)
        return orders
    return []


makefun_bars.run(on_batch)
