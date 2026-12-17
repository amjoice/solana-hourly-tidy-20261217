"""Hourly Solana momentum bot v1: 12h momentum, top-4, rebalance every 12 bars."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

history = {}
pending = None
orders_sent = 0


def on_batch(state, batch):
    global pending, orders_sent
    for bar in batch["bars"]:
        history.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    orders = []
    # Execute a target chosen last bar (sells settle before buys fund).
    if pending is not None:
        target, pending = pending, None
        cash = state.cash
        for sym in sorted(target):
            room = state.weight_room(sym)
            want = min(state.equity // 4, room, cash)
            held = state.value(sym, state.positions[sym].qty) if sym in state.positions else 0
            amt = want - held
            if amt > state.equity // 100 and amt >= 1_000_000:
                orders.append({"side": "buy", "symbol": sym,
                               "notional_quote_units": amt, "max_slippage_bps": 400})
                cash -= amt
        orders_sent += len(orders)
        return orders
    seq = state.seq - state.warmup_bars
    if seq >= 12 and seq % 12 == 0:
        scored = []
        for sym, closes in history.items():
            if len(closes) > 12:
                ret = closes[-1] / closes[-13] - 1.0
                if ret > 0.005:
                    scored.append((ret, sym))
        scored.sort(reverse=True)
        chosen = {sym for _, sym in scored[:4]}
        for sym in sorted(state.positions):
            if sym not in chosen:
                orders.append({"side": "sell", "symbol": sym,
                               "qty": state.positions[sym].qty, "max_slippage_bps": 800})
        pending = chosen
        orders_sent += len(orders)
        return orders
    return []


makefun_bars.run(on_batch)
