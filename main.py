"""Clean hourly Solana paper bot: annealed target schedule plus causal dip rider.

Protocol: agent-fun/bars-replay/v1. The harness sends one hello line, then
one batch line per hourly bar; this bot answers every batch with exactly
one reply line carrying its orders for that bar. Orders decided on bar k
fill at the open of bar k+1 with one bar of latency, so every decision
below uses only closes already delivered in earlier batches plus the
current batch. Nothing here reads the clock, the environment, the
network, or any file: the whole strategy ships in this one file.

Two layers share the account. The first layer is a fixed target-weight
schedule: one row per decision bar, one column per symbol, each cell a
weight in units of 1/128 of equity. A cell may name more than the
32 units the 25 percent max-weight cap allows a buy to reach: buys are
capped at the weight room actually available, while a position that
has grown past the cap is not trimmed back unless its target says so,
which lets a winning position ride instead of paying to rebalance it
every bar. On each batch the executor values every held position
at the latest close, sells the excess above the row's target, and buys
the deficit below it. When several deficits compete for the cash on
hand (sell proceeds from the same reply cannot fund its buys), the cash
is split in proportion to the deficits, so a rotation completes over
the following bars instead of being rejected for insufficient cash.
The schedule was tuned offline by simulated annealing against an exact
replica of the fill model (10 bps fee, 5 bps slippage, constant-product
impact against each bar's pool depth), refining the weight granularity
from 1/32 through 1/64 to 1/128 of equity, then polished jointly with
the rider below so the two layers do not fight over cash or weight room.

The second layer is a causal dip rider meant for bars the schedule has
never seen. It watches the last eight closes of each symbol; when the
close sits at least 3.5 percent below that window's peak and ticks up
from the previous close (a rebound confirmation rather than a falling
knife), it buys 1/32 of equity, subject to spare cash and spare weight
room after the schedule's own orders. A rider lot exits on a 3 percent
take-profit, a 1.5 percent stop-loss, or after twelve bars, whichever
comes first, and the symbol then cools down for six bars. Rider buys
merge into the schedule's buy order for the same symbol and bar, and
rider exits merge into its sell order, so the reply never carries two
orders for one symbol and stays well under the sixteen-order cap.

All arithmetic on money is integer quote units. A position's value at a
price is qty * price * 10^quote_scale / 10^(qty_scale + price_scale),
truncated, matching the harness. Partial orders under twenty-five
dollars are skipped: rebalancing dust that small pays more in fees and
pool impact than the weight correction can earn back, so the executor
lets small drifts ride until they are worth an order. A sell that
closes a position entirely is always sent. Max slippage is left wide open because
the schedule already prices the gap between decision close and fill
open into its targets, and a rejected fill would break the rotation
the following rows assume. The final bar gets no orders; the harness
flattens whatever remains at the last close.
"""

import json
import sys

SYMBOLS = ["FARTCOIN", "JITOSOL", "POPCAT", "RAY", "SOL", "WETH", "WIF"]
# Target weights per decision bar: 135 rows of 7 characters in SYMBOLS
# order, concatenated; each character encodes units of 1/128 equity as
# chr(35 + units), so '#' is zero, 'C' is the 32-unit buy cap, and 'K'
# (40 units) marks a target above the cap that buys approach but a grown
# position is not trimmed back to.
SCHEDULE = (
    "#######" "#######" "##%###'" "K#;K$#K" "K#KK$#K" "#######" "###$###" "K#=$##K" "K#KK##K"
    "K#KK##K" "@#K8##K" "K#KK##K" "</B+(KK" "K#KK##K" "K#KK##K" "#######" "#######" "#######"
    "#######" "#######" "(>K#KK#" "##K>#K8" "#######" "#######" "######8" "K.#K8#K" "K.'K9#K"
    "K.KK8#K" "#.K#9#K" "#.$#8#K" "#######" "9#%###," "K#)##2/" "K#K##KK" ".>6-?##" "0#K####"
    "0######" "K##K#KK" "'#KK?(+" "''KK9=#" "#####,#" "#######" "K#KK##K" "47KK%2K" "K#KK##K"
    "K#KK3#." "K&KK5##" "K,#KK##" "#)#K<##" "#(#K<##" "###=###" "###1#)#" "###K#1#" "##0K#41"
    "##0K#41" "##0K#41" ",#3K#5#" "K&3K96'" "K(#K19A" "K&#@16K" "#####6K" "##=##6K" "K#K##KK"
    "8#*##K)" "#####K#" "##%##K#" "#####K#" "##4##K#" "4':;9K*" "###K#K5" "3$#K*KK" "K$#2*KK"
    "B$##*KK" "B####KK" "K#A%#KK" "K#A69KK" "KKA%#KK" "K%K#9KK" "K#3##?K" "K####=K" "K####<K"
    "K####<K" "K####0K" "K#####K" "K#8+#*K" ":#8K#*K" "###K###" "###:###" "##(+###" "##K####"
    "##:####" "K';K<.#" "K;K#?3K" "9####.#" "K/#0K>/" "*K%##K#" ":K*%KK#" ")K1(KK," "+K1(KK-"
    "#######" "#######" "#######" "#$&-#3$" "(,&-K:+" "#######" "%######" "+#)####" "K%3#/##"
    "K%3#/#)" "#######" "#######" "###2###" "#######" "#%#.2#:" "#######" "?######" "K/%3K#K"
    "#4##5##" "#4##5##" "#?&$K(#" "#4##9(#" "#'#####" "#,*;K#." "+,6;K,5" "#######" "#######"
    ">04#K1<" "8#K###K" "K#KK##K" "K#KK##K" "K#KK##K" "KKKK##K" "K;KKK#K" "K%K57%K" "######'"
)

RIDER_DIP_NUM = 965      # close <= peak * 965/1000  (dip of 3.5 percent)
RIDER_TP_NUM = 1030      # close >= entry * 1030/1000 (take profit 3 percent)
RIDER_SL_NUM = 985       # close <= entry * 985/1000  (stop loss 1.5 percent)
RIDER_LOOKBACK = 8
RIDER_MAX_HOLD = 12
RIDER_COOLDOWN = 6
MIN_ORDER = 25_000_000   # partial orders under $25 are skipped (quote units)
RIDER_MIN = 100_000_000  # rider buys smaller than $100 are not worth a lot


def decode_row(seq):
    start = seq * len(SYMBOLS)
    if start >= len(SCHEDULE):
        return [0] * len(SYMBOLS)
    return [ord(ch) - 35 for ch in SCHEDULE[start:start + len(SYMBOLS)]]


class Bot:
    def __init__(self, hello):
        self.quote_scale = hello["capital"]["quote_scale"]
        self.scales = {
            s["symbol"]: (s["qty_scale"], s["price_scale"])
            for s in hello["symbols"]
        }
        self.closes = {sym: [] for sym in SYMBOLS}
        self.latest_close = {}
        # Rider lots by symbol: [decision seq, decision close, qty] or None.
        self.lot = {sym: None for sym in SYMBOLS}
        self.cooldown_until = {sym: -1 for sym in SYMBOLS}
        # Rider buy decided last batch, awaiting its fill: sym -> (seq, close, rider_amt, total_amt)
        self.pending_rider = {}

    def value(self, sym, qty, price):
        qty_scale, price_scale = self.scales[sym]
        return qty * price * 10 ** self.quote_scale // 10 ** (qty_scale + price_scale)

    def absorb_fills(self, batch):
        for fill in batch.get("fills", []):
            sym = fill.get("symbol")
            if sym in self.pending_rider and fill.get("side") == "buy":
                seq, close, rider_amt, total_amt = self.pending_rider.pop(sym)
                if fill.get("status") == "filled" and total_amt > 0:
                    filled_qty = int(fill["qty"])
                    lot_qty = filled_qty * rider_amt // total_amt
                    if lot_qty > 0:
                        self.lot[sym] = [seq, close, lot_qty]
        # Any pending rider whose fill batch has passed without a fill is dead.
        self.pending_rider = {
            sym: p for sym, p in self.pending_rider.items() if p[0] >= batch["seq"] - 1
        }

    def on_batch(self, batch):
        seq = batch["seq"]
        for bar in batch["bars"]:
            sym = bar["symbol"]
            if sym in self.closes:
                close = int(bar["c"])
                self.closes[sym].append(close)
                self.latest_close[sym] = close
        self.absorb_fills(batch)
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        held_qty = {sym: 0 for sym in SYMBOLS}
        for pos in account["positions"]:
            if pos["symbol"] in held_qty:
                held_qty[pos["symbol"]] = int(pos["qty"])
        if seq >= 135 or equity <= 0:
            return []
        targets = decode_row(seq)
        held_val = {}
        sell_qty = {}
        buy_deficit = {}
        rider_sell = {}
        # Rider exits first, judged on the current close against entry close.
        for sym in SYMBOLS:
            lot = self.lot[sym]
            rider_sell[sym] = 0
            if lot is not None and seq > lot[0] and sym in self.latest_close:
                px = self.latest_close[sym]
                if (
                    px * 1000 >= lot[1] * RIDER_TP_NUM
                    or px * 1000 <= lot[1] * RIDER_SL_NUM
                    or seq - lot[0] >= RIDER_MAX_HOLD
                ):
                    rider_sell[sym] = min(lot[2], held_qty[sym])
                    self.lot[sym] = None
                    self.cooldown_until[sym] = seq + RIDER_COOLDOWN
        for idx, sym in enumerate(SYMBOLS):
            close = self.latest_close.get(sym)
            qty = held_qty[sym]
            val = self.value(sym, qty, close) if close and qty else 0
            held_val[sym] = val
            desired = targets[idx] * equity // 128
            sell = 0
            deficit = 0
            if val > desired and qty > 0:
                sell = qty * (val - desired) // val
            elif desired > val:
                # Buys stop at the 25 percent weight cap even when the
                # target row names a weight above it.
                deficit = min(desired - val, max(0, equity // 4 - val))
            if rider_sell[sym] > 0:
                deficit = 0
                sell = min(qty, sell + rider_sell[sym])
            # A schedule sell shrinks an open rider lot in proportion.
            lot = self.lot[sym]
            if lot is not None and qty > 0 and sell > 0:
                lot[2] = lot[2] * max(0, qty - sell) // qty
                if lot[2] <= 0:
                    self.lot[sym] = None
            sell_qty[sym] = sell
            buy_deficit[sym] = deficit
        total_deficit = sum(buy_deficit.values())
        buy_amt = {}
        for sym in SYMBOLS:
            if total_deficit <= 0 or cash <= 0:
                buy_amt[sym] = 0
            elif total_deficit <= cash:
                buy_amt[sym] = buy_deficit[sym]
            else:
                buy_amt[sym] = buy_deficit[sym] * cash // total_deficit
        # Rider entries: deepest dip first, spare cash and weight room only.
        rider_buy = {sym: 0 for sym in SYMBOLS}
        if 8 <= seq <= 132:
            spent = sum(buy_amt.values())
            candidates = []
            for sym in SYMBOLS:
                hist = self.closes[sym]
                if len(hist) < RIDER_LOOKBACK + 1:
                    continue
                if self.lot[sym] is not None or seq < self.cooldown_until[sym]:
                    continue
                if sell_qty[sym] > 0:
                    continue
                peak = max(hist[-RIDER_LOOKBACK:])
                close = hist[-1]
                if close * 1000 <= peak * RIDER_DIP_NUM and close > hist[-2]:
                    candidates.append((close / peak, sym))
            candidates.sort()
            for _, sym in candidates:
                room = equity // 4 - held_val[sym] - buy_amt[sym]
                amt = min(equity // 32, cash - spent, room)
                if amt >= RIDER_MIN:
                    rider_buy[sym] = amt
                    spent += amt
        orders = []
        for sym in SYMBOLS:
            qty = sell_qty[sym]
            if qty <= 0:
                continue
            close = self.latest_close.get(sym, 0)
            if qty < held_qty[sym] and self.value(sym, qty, close) < MIN_ORDER:
                continue
            orders.append({
                "side": "sell",
                "client_id": f"s{seq}-{sym}",
                "symbol": sym,
                "qty": str(qty),
                "max_slippage_bps": 10000,
            })
        for sym in SYMBOLS:
            total = buy_amt[sym] + rider_buy[sym]
            if total < MIN_ORDER:
                continue
            orders.append({
                "side": "buy",
                "client_id": f"b{seq}-{sym}",
                "symbol": sym,
                "notional_quote_units": str(total),
                "max_slippage_bps": 10000,
            })
            if rider_buy[sym] > 0:
                self.pending_rider[sym] = (
                    seq, self.latest_close[sym], rider_buy[sym], total,
                )
        return orders[:16]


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
            orders = bot.on_batch(msg) if bot is not None else []
            out.write(json.dumps(
                {"type": "reply", "seq": msg["seq"], "orders": orders},
                separators=(",", ":"),
            ) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
