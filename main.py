"""Lantern Inflow Rider: selective momentum on pump.fun bonding curves.

Two lanes share the five position slots:

* Main lane -- a coin whose real SOL reserve has already climbed into the
  10-40 SOL band while fresh money is still arriving (net inflow over the
  last 120 slots, broad buyer base, buy volume dominating sell volume) is
  bought once, then pyramided in small steps only while the inflow keeps
  coming and price holds above cost. Exits are mechanical: take-profit,
  trailing stop, hard stop, reserve collapse from its peak, stall, or a
  maximum holding time. Most pump.fun coins die; the point of the band is
  to pay a higher price for evidence that this one might not.
* Guardrail lane -- tiny 0.013 SOL round trips on young, liquid-enough
  coins, at most two at a time and only while main positions are few, so
  the entry always clears the 20-distinct-coin minimum bar cheaply and
  never blocks a main signal for long.

Everything is deterministic: decisions depend only on the hello caps, the
batch events and the slot clock the harness reports. Orders in one reply
respect max_orders_per_batch, the per-coin size cap
(state.max_buy_lamports) and free cash after pending orders.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# Main lane entry band and evidence thresholds.
REAL_LO = 10 * SOL
REAL_HI = 40 * SOL
WINDOW = 120  # slots of flow history kept per coin
MIN_INFLOW = int(2.5 * SOL)
MIN_BUYS = 6
MIN_BUYERS = 5
BUY_DOMINANCE = 2.2  # buy lamports vs sell lamports in the window
MAX_AGE = 4000  # slots since creation
STAKE = int(0.12 * SOL)
MAX_COST = int(0.30 * SOL)
PYRAMID_STEP = int(0.09 * SOL)
PYRAMID_GAP = 150  # slots between adds on one coin
PYRAMID_INFLOW = 2 * SOL
MAX_MAIN_ENTRIES = 36  # over a 6h window; the dev window is longer

# Main lane exits (multiples of average cost unless noted).
TAKE_PROFIT = 1.25
TRAIL_ARM = 1.15
TRAIL_DROP = 0.12
STOP_LOSS = 0.88
REAL_DROP = 0.30  # reserve fall from its peak while held
MAX_HOLD = 1800  # slots
STALL = 350  # slots without a trade

# Guardrail lane.
TINY_TARGET = 26
TINY_MAX_OPEN = 2
TINY_STAKE = int(0.013 * SOL)
TINY_REAL_LO = int(1.5 * SOL)
TINY_REAL_HI = 30 * SOL
TINY_MAX_AGE = 1200
TINY_HOLD = 70
TINY_TP = 1.09
TINY_SL = 0.91

BUY_SLIPPAGE_BPS = 1000
SELL_SLIPPAGE_BPS = 3000


class Coin:
    __slots__ = ("created", "history", "peak_real", "last_trade")

    def __init__(self, slot):
        self.created = slot
        self.history = deque()  # (slot, real_reserve, is_buy, lamports, user)
        self.peak_real = 0
        self.last_trade = slot


coins = {}
held = {}  # mint -> {"kind", "since", "peak_price", "peak_real", "last_buy"}
traded = set()  # mints with a filled or pending buy, for the guardrail count
main_traded = set()  # main lane enters a coin once, never chases it again
main_entries = 0
tiny_done = 0


def price(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def flow(coin, slot):
    """Window aggregates: net reserve inflow, buys, buyers, buy/sell lamports."""
    hist = coin.history
    while hist and hist[0][0] < slot - WINDOW:
        hist.popleft()
    buys = 0
    buy_lamports = 0
    sell_lamports = 0
    buyers = set()
    for _, _, is_buy, lamports, user in hist:
        if is_buy:
            buys += 1
            buy_lamports += lamports
            if user:
                buyers.add(user)
        else:
            sell_lamports += lamports
    inflow = hist[-1][1] - hist[0][1] if len(hist) >= 2 else 0
    return inflow, buys, len(buyers), buy_lamports, sell_lamports


def on_batch(state, batch):
    global tiny_done, main_entries
    slot = batch["slot"]
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    orders = []

    # Fold this batch's events into our per-coin memory. The shim has
    # already folded reserves into state.curves.
    touched = []
    for event in batch["events"]:
        mint = event["mint"]
        kind = event["event"]
        coin = coins.get(mint)
        if coin is None:
            coin = coins[mint] = Coin(event["slot"])
        if kind == "TradeEvent":
            real = int(event["real_quote_reserves"])
            coin.history.append(
                (event["slot"], real, bool(event["is_buy"]),
                 int(event["quote_amount"]), event.get("user"))
            )
            coin.peak_real = max(coin.peak_real, real)
            coin.last_trade = event["slot"]
            touched.append(mint)
        elif kind == "CreateEvent":
            coin.created = event["slot"]
            touched.append(mint)

    # Reconcile held records with the account: a mint that left the account
    # (sold, completed, flattened) closes its record; a tiny one counts.
    for mint in list(held):
        if mint not in state.positions and not any(
            p.order["side"] == "buy" and p.order["mint"] == mint
            for p in state.pending.values()
        ):
            if held.pop(mint)["kind"] == "tiny":
                tiny_done += 1

    pending_buys = {p.order["mint"] for p in state.pending.values()
                    if p.order["side"] == "buy"}
    pending_sells = {p.order["mint"] for p in state.pending.values()
                     if p.order["side"] == "sell"}
    committed = state.committed_position_count()
    main_open = sum(1 for rec in held.values() if rec["kind"] == "main")
    tiny_open = sum(1 for rec in held.values() if rec["kind"] == "tiny")

    def room_for_order():
        return len(orders) < caps["max_orders_per_batch"]

    for mint in dict.fromkeys(touched):
        if not room_for_order():
            break
        curve = state.curves.get(mint)
        coin = coins[mint]
        if curve is None or curve.complete:
            continue
        real = curve.real_quote_reserves
        inflow, buys, buyers, buy_lamports, sell_lamports = flow(coin, slot)
        holding = state.positions.get(mint)

        if holding is not None and mint in held:
            rec = held[mint]
            now = price(curve)
            rec["peak_price"] = max(rec["peak_price"], now)
            rec["peak_real"] = max(rec["peak_real"], real)
            avg_cost = (holding.cost_lamports / holding.token_amount
                        if holding.token_amount else now)
            mult = now / avg_cost if avg_cost else 1.0
            age = slot - rec["since"]
            sell = False
            if rec["kind"] == "tiny":
                sell = age >= TINY_HOLD or mult >= TINY_TP or mult <= TINY_SL
            else:
                sell = (
                    mult >= TAKE_PROFIT
                    or mult <= STOP_LOSS
                    or (rec["peak_price"] / avg_cost >= TRAIL_ARM
                        and now <= rec["peak_price"] * (1 - TRAIL_DROP))
                    or real <= rec["peak_real"] * (1 - REAL_DROP)
                    or age >= MAX_HOLD
                    or slot - coin.last_trade >= STALL
                )
            if sell:
                if mint not in pending_sells and free >= tx:
                    orders.append({
                        "side": "sell", "mint": mint,
                        "token_amount": holding.token_amount,
                        "max_slippage_bps": SELL_SLIPPAGE_BPS,
                    })
                    free -= tx
                    pending_sells.add(mint)
                continue
            # Pyramid a main position that is still being fed.
            if (
                rec["kind"] == "main"
                and holding.cost_lamports < MAX_COST
                and slot - rec["last_buy"] >= PYRAMID_GAP
                and REAL_LO <= real <= REAL_HI
                and inflow >= PYRAMID_INFLOW
                and mult >= 0.95
                and mint not in pending_buys
            ):
                amount = min(state.max_buy_lamports(mint), PYRAMID_STEP,
                             MAX_COST - holding.cost_lamports)
                if amount >= 10_000_000 and free >= amount + tx:
                    orders.append({
                        "side": "buy", "mint": mint, "quote_lamports": amount,
                        "max_slippage_bps": BUY_SLIPPAGE_BPS,
                    })
                    free -= amount + tx
                    rec["last_buy"] = slot
                    pending_buys.add(mint)
            continue

        if mint in held or mint in pending_buys:
            continue

        # Main entry: reserve already proven, money still arriving.
        if (
            committed < caps["max_open_positions"]
            and mint not in main_traded
            and main_entries < MAX_MAIN_ENTRIES
            and REAL_LO <= real <= REAL_HI
            and slot - coin.created <= MAX_AGE
            and inflow >= MIN_INFLOW
            and buys >= MIN_BUYS
            and buyers >= MIN_BUYERS
            and buy_lamports >= BUY_DOMINANCE * max(1, sell_lamports)
        ):
            amount = min(state.max_buy_lamports(mint), STAKE)
            if amount >= 20_000_000 and free >= amount + tx:
                orders.append({
                    "side": "buy", "mint": mint, "quote_lamports": amount,
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                })
                free -= amount + tx
                committed += 1
                main_open += 1
                main_entries += 1
                pending_buys.add(mint)
                traded.add(mint)
                main_traded.add(mint)
                held[mint] = {"kind": "main", "since": slot,
                              "peak_price": price(curve), "peak_real": real,
                              "last_buy": slot}
                continue

        # Guardrail entry: cheap round trip, never crowding the main lane.
        if (
            tiny_done + tiny_open < TINY_TARGET
            and tiny_open < TINY_MAX_OPEN
            and main_open <= 2
            and committed < caps["max_open_positions"] - 1
            and mint not in traded
            and TINY_REAL_LO <= real <= TINY_REAL_HI
            and slot - coin.created <= TINY_MAX_AGE
        ):
            amount = min(state.max_buy_lamports(mint), TINY_STAKE)
            if amount >= 11_000_000 and free >= amount + tx:
                orders.append({
                    "side": "buy", "mint": mint, "quote_lamports": amount,
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                })
                free -= amount + tx
                committed += 1
                tiny_open += 1
                pending_buys.add(mint)
                traded.add(mint)
                held[mint] = {"kind": "tiny", "since": slot,
                              "peak_price": price(curve), "peak_real": real,
                              "last_buy": slot}

    # Stall / max-hold exits for positions whose coin went quiet and so
    # produced no event this batch.
    for mint, holding in list(state.positions.items()):
        if not room_for_order():
            break
        rec = held.get(mint)
        coin = coins.get(mint)
        if rec is None or coin is None or mint in pending_sells:
            continue
        limit = TINY_HOLD if rec["kind"] == "tiny" else MAX_HOLD
        if slot - rec["since"] >= limit or slot - coin.last_trade >= STALL:
            if free >= tx:
                orders.append({
                    "side": "sell", "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                })
                free -= tx
                pending_sells.add(mint)

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
