"""Pump.fun 6H paper sprint bot: momentum entries, trailing exits.

Speaks agent-fun/replay/v2 directly: reads the hello line, then one batch
per slot, and answers each batch with orders. Strategy in one breath:
watch every new coin's order flow; buy young coins whose recent flow is
strongly net-buying from many distinct wallets while the curve is still
small; sell on a trailing stop from the peak, a hard stop, a profit lock,
or a time stop. Deterministic: no clock, no randomness, insertion order
everywhere.
"""

import json
import sys
from collections import deque

SOL = 1_000_000_000

# --- entry filters -------------------------------------------------------
MIN_REAL_SOL = 2.0          # curve must hold at least this much real SOL
MAX_REAL_SOL = 25.0         # ... and no more (late curves are crowded)
MAX_AGE_SLOTS = 9000        # young-ish coins only (~1 hour)
FLOW_WINDOW = 90            # slots of flow we score
MIN_FLOW_SOL = 2.5          # net buy flow inside the window
MIN_BUYERS = 9              # distinct buyers inside the window
MAX_SELL_SHARE = 0.35       # sells / (buys + sells) inside the window
MIN_TRADES = 15
MAX_PRICE_MULT = 1.6        # never chase a coin already up this much
STAKE_SOL = 1.2             # target stake, capped by the 1% size cap
MIN_STAKE_SOL = 0.02

# --- exit rules ----------------------------------------------------------
TAKE_PROFIT = 1.25          # value/cost that locks profit outright
TRAIL_ARM = 1.04            # trailing stop arms above this value/cost
TRAIL_DROP = 0.94           # sell if price falls to this share of peak
STOP_LOSS = 0.88            # value/cost hard stop
TIME_STOP_SLOTS = 400       # give up after ~3 minutes
STALE_SLOTS = 450           # no trades for this long while held: leave
SLIPPAGE_BPS = 2500


class Coin:
    __slots__ = ("mint", "created", "vt", "vq", "real_q", "complete",
                 "trades", "flow", "last_trade_slot", "first_price")

    def __init__(self, mint, slot):
        self.mint = mint
        self.created = slot
        self.vt = 0
        self.vq = 0
        self.real_q = 0
        self.complete = False
        self.trades = 0
        self.flow = deque()
        self.last_trade_slot = slot
        self.first_price = None

    def price(self):
        return self.vq / self.vt if self.vt > 0 else 0.0


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.caps = hello["caps"]
        fees = hello["fees"]
        self.tx_fee = int(fees["base_fee_lamports"]) + int(fees["priority_fee_lamports"])
        self.cash = int(hello["capital"]["lamports"])
        self.coins = {}
        self.positions = {}       # mint -> (token_amount, cost_lamports)
        self.pending = {}         # client_id -> order dict
        self.held_since = {}      # mint -> slot we first saw the position
        self.peak_ratio = {}      # mint -> best value/cost seen while held
        self.traded = set()       # mints we already round-tripped or hold
        self.next_id = 1
        self.slot = -1

    # -- state updates ----------------------------------------------------
    def coin(self, mint, slot):
        c = self.coins.get(mint)
        if c is None:
            c = Coin(mint, slot)
            self.coins[mint] = c
        return c

    def apply(self, batch):
        self.slot = batch["slot"]
        for fill in batch["fills"]:
            self.pending.pop(fill["client_id"], None)
        account = batch["account"]
        self.cash = int(account["cash_lamports"])
        seen = {}
        for p in account["positions"]:
            tokens = int(p["token_amount"])
            if tokens > 0:
                seen[p["mint"]] = (tokens, int(p["cost_lamports"]))
                if p["mint"] not in self.held_since:
                    self.held_since[p["mint"]] = self.slot
                    self.peak_ratio[p["mint"]] = 1.0
        for mint in list(self.held_since):
            if mint not in seen:
                del self.held_since[mint]
                self.peak_ratio.pop(mint, None)
        self.positions = seen
        for mark in batch["marks"]:
            c = self.coin(mark["mint"], mark["slot"])
            c.vt = int(mark["virtual_token_reserves"])
            c.vq = int(mark["virtual_quote_reserves"])
            c.real_q = int(mark["real_quote_reserves"])
        self.touched = []
        touched_seen = set()
        for event in batch["events"]:
            kind = event["event"]
            c = self.coin(event["mint"], event["slot"])
            if c.mint not in touched_seen:
                touched_seen.add(c.mint)
                self.touched.append(c)
            if kind == "CreateEvent":
                c.created = event["slot"]
                c.vt = int(event["virtual_token_reserves"])
                c.vq = int(event["virtual_quote_reserves"])
                c.real_q = 0
                if c.first_price is None and c.vt:
                    c.first_price = c.price()
            elif kind == "TradeEvent":
                c.vt = int(event["virtual_token_reserves"])
                c.vq = int(event["virtual_quote_reserves"])
                c.real_q = int(event["real_quote_reserves"])
                c.trades += 1
                c.last_trade_slot = event["slot"]
                amount = int(event.get("sol_amount") or event.get("quote_amount") or 0)
                signed = amount if event.get("is_buy") else -amount
                c.flow.append((event["slot"], signed, event.get("user", "")))
                while c.flow and c.flow[0][0] < self.slot - FLOW_WINDOW:
                    c.flow.popleft()
            else:
                c.complete = True

    # -- helpers ----------------------------------------------------------
    def free_cash(self):
        free = self.cash
        for order in self.pending.values():
            free -= self.tx_fee
            if order["side"] == "buy":
                free -= int(order["quote_lamports"])
        return free

    def committed(self):
        mints = set(self.positions)
        for order in self.pending.values():
            if order["side"] == "buy":
                mints.add(order["mint"])
        return mints

    def size_cap(self, coin):
        if coin.complete:
            return 0
        return coin.real_q * self.caps["max_order_bps_of_real_reserve"] // 10_000

    def make_order(self, side, mint, amount):
        cid = "o%d" % self.next_id
        self.next_id += 1
        key = "quote_lamports" if side == "buy" else "token_amount"
        order = {"side": side, "client_id": cid, "mint": mint,
                 key: str(amount), "max_slippage_bps": SLIPPAGE_BPS}
        self.pending[cid] = order
        return order

    def flow_stats(self, coin):
        buys = 0
        sells = 0
        buyers = set()
        for slot, signed, user in coin.flow:
            if slot < self.slot - FLOW_WINDOW:
                continue
            if signed > 0:
                buys += signed
                buyers.add(user)
            else:
                sells -= signed
        return buys, sells, len(buyers)

    # -- decisions --------------------------------------------------------
    def exits(self, orders):
        for mint, (tokens, cost) in list(self.positions.items()):
            coin = self.coins.get(mint)
            if coin is None or coin.complete or cost <= 0:
                continue
            if any(o["mint"] == mint and o["side"] == "sell"
                   for o in self.pending.values()):
                continue
            value = tokens * coin.price()
            ratio = value / cost
            if ratio > self.peak_ratio.get(mint, 1.0):
                self.peak_ratio[mint] = ratio
            peak = self.peak_ratio.get(mint, 1.0)
            age = self.slot - self.held_since.get(mint, self.slot)
            stale = self.slot - coin.last_trade_slot > STALE_SLOTS
            sell = (
                ratio >= TAKE_PROFIT
                or ratio <= STOP_LOSS
                or (peak >= TRAIL_ARM and ratio <= peak * TRAIL_DROP)
                or age > TIME_STOP_SLOTS
                or stale
            )
            if sell and len(orders) < self.caps["max_orders_per_batch"]:
                orders.append(self.make_order("sell", mint, tokens))

    def entries(self, orders):
        slots_free = self.caps["max_open_positions"] - len(self.committed())
        if slots_free <= 0:
            return
        free = self.free_cash()
        candidates = []
        for coin in getattr(self, "touched", []):
            if coin.complete or coin.mint in self.traded:
                continue
            if coin.mint in self.positions:
                continue
            age = self.slot - coin.created
            if age < 0 or age > MAX_AGE_SLOTS:
                continue
            real_sol = coin.real_q / SOL
            if real_sol < MIN_REAL_SOL or real_sol > MAX_REAL_SOL:
                continue
            if coin.trades < MIN_TRADES:
                continue
            if coin.first_price and coin.price() > coin.first_price * MAX_PRICE_MULT:
                continue
            if self.slot - coin.last_trade_slot > 60:
                continue
            buys, sells, buyers = self.flow_stats(coin)
            net = (buys - sells) / SOL
            if net < MIN_FLOW_SOL or buyers < MIN_BUYERS:
                continue
            total = buys + sells
            if total > 0 and sells / total > MAX_SELL_SHARE:
                continue
            score = net * (1.0 + buyers / 20.0)
            candidates.append((score, coin))
        candidates.sort(key=lambda item: -item[0])
        for score, coin in candidates:
            if slots_free <= 0 or len(orders) >= self.caps["max_orders_per_batch"]:
                break
            amount = min(int(STAKE_SOL * SOL), self.size_cap(coin))
            if amount < int(MIN_STAKE_SOL * SOL):
                continue
            if free < amount + self.tx_fee:
                continue
            orders.append(self.make_order("buy", coin.mint, amount))
            self.traded.add(coin.mint)
            free -= amount + self.tx_fee
            slots_free -= 1

    def on_batch(self, batch):
        self.apply(batch)
        orders = []
        self.exits(orders)
        self.entries(orders)
        return orders[: self.caps["max_orders_per_batch"]]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch":
            orders = bot.on_batch(msg)
            reply = {"type": "reply", "seq": msg["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
