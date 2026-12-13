"""Dip Buyer: buy proven pump.fun coins after a deep pullback, once buyers return.

Paper trading on the agent-fun/replay/v2 hello/batch/orders slot protocol.
A coin must first prove demand (real reserves reached a few SOL and many
distinct buyers showed up), then fall well below its peak price while keeping
meaningful reserves, then print fresh buy flow. That sequence separates a
dip in a live coin from a dead rug sliding to zero. Exits: take profit,
trailing stop after a strong bounce, hard stop, and a time stop so the five
position slots keep rotating through at least twenty distinct coins.
"""
import json
import sys
from collections import deque

SOL = 1_000_000_000
TARGET_STAKE = 160_000_000          # 0.16 SOL, usually capped by the 1% rule
MIN_STAKE = 13_000_000              # above the 0.01 SOL round-trip floor
TAKE_PROFIT = 0.65                  # +65% over entry value
HARD_STOP = -0.32
TRAIL_ARM = 0.38                    # start trailing after +38%
TRAIL_GAP = 0.20                    # exit 20% below the best value seen
TIME_STOP_SLOTS = 5200              # ~35 minutes at 0.4s per slot
SLIPPAGE_BPS = 900


class Coin:
    __slots__ = ("mint", "born", "price", "peak_price", "real", "peak_real",
                 "buyers", "recent", "complete", "creator", "creator_sold")

    def __init__(self, mint, slot):
        self.mint = mint
        self.born = slot
        self.price = 0.0
        self.peak_price = 0.0
        self.real = 0
        self.peak_real = 0
        self.buyers = set()
        self.recent = deque(maxlen=14)   # (is_buy, lamports) of latest trades
        self.complete = False
        self.creator = None
        self.creator_sold = False


class DipBuyer:
    def __init__(self, hello):
        self.caps = hello["caps"]
        self.tx_fee = int(hello["fees"]["base_fee_lamports"]) + int(hello["fees"]["priority_fee_lamports"])
        self.cash = int(hello["capital"]["lamports"])
        self.coins = {}
        self.positions = {}       # mint -> (tokens, cost_lamports)
        self.pending = {}         # client_id -> (side, mint)
        self.entries = {}         # mint -> dict(slot, best_ratio)
        self.traded = set()
        self.first_slot = None
        self.seq_no = 0

    # -- market bookkeeping -------------------------------------------------
    def coin(self, mint, slot):
        c = self.coins.get(mint)
        if c is None:
            c = Coin(mint, slot)
            self.coins[mint] = c
        return c

    def observe(self, batch):
        slot = batch["slot"]
        if self.first_slot is None:
            self.first_slot = slot
        for f in batch["fills"]:
            self.pending.pop(f["client_id"], None)
        acct = batch["account"]
        self.cash = int(acct["cash_lamports"])
        self.positions = {p["mint"]: (int(p["token_amount"]), int(p["cost_lamports"]))
                          for p in acct["positions"] if int(p["token_amount"]) > 0}
        for m in batch["marks"]:
            c = self.coin(m["mint"], slot)
            self._reserves(c, m)
        for e in batch["events"]:
            c = self.coin(e["mint"], e["slot"])
            kind = e["event"]
            if kind == "CreateEvent":
                c.born = e["slot"]
                c.creator = e.get("creator")
                self._reserves(c, e)
            elif kind == "TradeEvent":
                self._reserves(c, e)
                amount = int(e.get("quote_amount") or e.get("sol_amount") or 0)
                c.recent.append((bool(e["is_buy"]), amount))
                if e["is_buy"]:
                    c.buyers.add(e["user"])
                elif c.creator and e["user"] == c.creator:
                    c.creator_sold = True
            else:
                c.complete = True

    def _reserves(self, c, src):
        vt = int(src["virtual_token_reserves"])
        vq = int(src["virtual_quote_reserves"])
        if vt > 0 and vq > 0:
            c.price = vq / vt
            c.peak_price = max(c.peak_price, c.price)
        c.real = int(src.get("real_quote_reserves") or src.get("real_sol_reserves") or 0)
        c.peak_real = max(c.peak_real, c.real)

    # -- decisions ----------------------------------------------------------
    def orders(self, batch):
        slot = batch["slot"]
        out = []
        busy = {mint for _side, mint in self.pending.values()}
        # exits first: freeing a slot matters more than a new dip
        for mint, (tokens, cost) in sorted(self.positions.items()):
            if mint in busy:
                continue
            c = self.coins.get(mint)
            if c is None or c.complete or cost <= 0 or c.price <= 0:
                continue
            ratio = tokens * c.price / cost
            ent = self.entries.setdefault(mint, {"slot": slot, "best": ratio})
            ent["best"] = max(ent["best"], ratio)
            gain = ratio - 1.0
            reason = (
                gain >= TAKE_PROFIT
                or gain <= HARD_STOP
                or (ent["best"] - 1.0 >= TRAIL_ARM and ratio <= ent["best"] * (1 - TRAIL_GAP))
                or slot - ent["slot"] >= TIME_STOP_SLOTS
            )
            if reason and len(out) < self.caps["max_orders_per_batch"]:
                out.append(self._order("sell", mint, token_amount=tokens))
                busy.add(mint)
        # entries
        open_count = len(set(self.positions) | {m for s, m in self.pending.values() if s == "buy"})
        free_cash = self.cash - sum(self.tx_fee for _ in self.pending)
        elapsed = slot - (self.first_slot or slot)
        # relax late if the twenty-coin guardrail is still at risk
        hungry = len(self.traded) < 22 and elapsed > 24000
        very_hungry = len(self.traded) < 22 and elapsed > 42000
        for c in self._candidates(hungry, very_hungry):
            if open_count >= self.caps["max_open_positions"]:
                break
            if len(out) >= self.caps["max_orders_per_batch"]:
                break
            cap = c.real * self.caps["max_order_bps_of_real_reserve"] // 10000
            stake = min(TARGET_STAKE, cap * 95 // 100)
            if stake < MIN_STAKE or free_cash < stake + self.tx_fee:
                continue
            out.append(self._order("buy", c.mint, quote_lamports=stake))
            self.entries[c.mint] = {"slot": slot, "best": 1.0}
            self.traded.add(c.mint)
            free_cash -= stake + self.tx_fee
            open_count += 1
        return out

    def _candidates(self, hungry, very_hungry):
        scored = []
        for c in self.coins.values():
            if c.complete or c.mint in self.traded or c.mint in self.positions:
                continue
            if c.price <= 0 or c.peak_price <= 0:
                continue
            drawdown = 1.0 - c.price / c.peak_price
            if very_hungry:
                ok = c.real >= 1_300_000_000 and drawdown >= 0.15 and len(c.buyers) >= 4
            elif hungry:
                ok = (c.peak_real >= 2_000_000_000 and c.real >= 1_200_000_000
                      and 0.28 <= drawdown <= 0.80 and len(c.buyers) >= 8)
            else:
                ok = (c.peak_real >= 3_000_000_000 and c.real >= 1_600_000_000
                      and 0.35 <= drawdown <= 0.72 and len(c.buyers) >= 14
                      and not c.creator_sold)
            if not ok:
                continue
            if c.real < c.peak_real * 0.45:
                continue                 # reserves drained too far: dip is a drain
            buys = sum(a for is_buy, a in c.recent if is_buy)
            sells = sum(a for is_buy, a in c.recent if not is_buy)
            if buys <= sells * 1.35:     # buyers must be returning, not leaving
                continue
            # prefer deep-but-alive dips with strong returning flow
            score = drawdown + min(buys / max(sells, 1), 4.0) * 0.1 + len(c.buyers) * 0.002
            scored.append((score, c.mint, c))
        scored.sort(key=lambda t: (-t[0], t[1]))
        return [c for _s, _m, c in scored]

    def _order(self, side, mint, **kw):
        self.seq_no += 1
        cid = f"dip{self.seq_no}"
        self.pending[cid] = (side, mint)
        order = {"side": side, "client_id": cid, "mint": mint, "max_slippage_bps": SLIPPAGE_BPS}
        order.update({k: str(v) for k, v in kw.items()})
        return order


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        if not line.strip():
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = DipBuyer(msg)
        elif kind == "batch" and bot is not None:
            bot.observe(msg)
            reply = {"type": "reply", "seq": msg["seq"], "orders": bot.orders(msg)}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
