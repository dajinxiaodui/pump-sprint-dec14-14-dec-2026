"""Second-dip stabilisation bot for the pump.fun 6h paper replay.

Core idea (mean reversion, not momentum): most pump.fun coins that survive
their first minutes overshoot, then bleed as early buyers exit. This bot
never chases a rising coin and never snipes a newborn. It waits for a
seasoned, still-liquid coin to fall a long way from its own observed peak
and then *stop falling*: the trough is a little old, recent sell volume is
shrinking versus the window before it, small buyers are returning, and the
price is drifting sideways-to-up. Only then does it buy the dip, betting on
a partial bounce toward the pre-capitulation range rather than a new high.

Risk shape: one entry per mint (never average into a rug), a hard stop, a
staged take-profit (bank half, trail the rest), a time exit, a renewed-low
exit, a losing-streak pause and an equity kill-switch that arms once the
20-coin round-trip guardrail is safe. If the guardrail pace falls behind,
the dip/stabilisation filters relax in steps and stakes shrink, so the
bot still banks its 20 distinct round trips of at least 0.01 SOL.

Protocol: agent-fun/replay/v2 via vendor/makefun_bot.py. The hello message
carries caps/fees/capital; each batch carries events, marks, fills and the
account for one slot; we answer every batch with a list of orders (possibly
empty). Everything is deterministic: no clock, no environment, no random,
and candidate ties break on the mint string.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry filters (strict mode) -------------------------------------------
MIN_AGE_SLOTS = 900            # ~6 min: seasoned coins only, no sniping
MAX_AGE_SLOTS = 21_600         # ~2.4 h: older than that the bounce is stale
MIN_REAL_SOL = 20.0            # still-liquid curve (also lifts the size cap)
MAX_REAL_SOL = 85.0            # near completion the curve dynamics change
MIN_DIP = 0.30                 # at least 30% below the observed peak ...
MAX_DIP = 0.65                 # ... but not a 90% corpse
STABLE_SLOTS = 150             # ~1 min stabilisation window
PRIOR_SLOTS = 150              # window before it, for sell-exhaustion check
MIN_TROUGH_AGE = 45            # the low must not be printing right now
MAX_STABLE_RANGE = 0.16        # sideways: window high/low within 16%
MIN_STABLE_RET = -0.02         # not still sliding
MAX_STABLE_RET = 0.09          # not already bouncing away without us
MIN_BUY_SHARE = 0.55           # buyers returning in the stable window
MIN_DISTINCT_BUYERS = 5
MAX_BIGGEST_SHARE = 0.40       # no single print dominating the tape
MIN_TRADES_STABLE = 8

# --- sizing / portfolio -----------------------------------------------------
BASE_STAKE = int(0.30 * SOL)
MIN_STAKE = int(0.03 * SOL)    # comfortably over the 0.01 SOL guardrail
MAX_CONCURRENT = 4             # harness cap is 5; keep one slot of headroom
BUY_SLIPPAGE_BPS = 800
SELL_SLIPPAGE_BPS = 2000       # exits matter more than the last percent

# --- exits ------------------------------------------------------------------
STOP_LOSS = -0.11
FIRST_TAKE = 0.16              # sell half here ...
TRAIL_GIVEBACK = 0.07          # ... then trail the rest by 7 points
FINAL_TAKE = 0.45
MAX_HOLD_SLOTS = 1_800         # ~12 min: a bounce that has not come is dead
RENEWED_LOW = 0.92             # below 92% of the entry trough: thesis broken
FLOW_COLLAPSE_SHARE = 0.78     # recent tape mostly sells while we are red

# --- guardrails / kill-switch ------------------------------------------------
GUARDRAIL_COINS = 20
WINDOW_SLOTS_TOTAL = 54_000    # ~6 h of slots, only to pace the guardrail
KILL_EQUITY = int(9.15 * SOL)  # stop opening once down 8.5%, guardrail safe
LOSS_STREAK_PAUSE = 5
PAUSE_SLOTS = 1_200


class Tape:
    """Per-mint observations: (slot, price, signed_sol_lamports, user)."""

    __slots__ = ("obs", "first_slot", "peak_price", "entered")

    def __init__(self, slot):
        self.obs = deque(maxlen=600)
        self.first_slot = slot
        self.peak_price = 0.0
        self.entered = False


class Position:
    __slots__ = ("entry_slot", "entry_price", "trough_price", "peak_ret",
                 "banked_half", "buy_lamports", "sell_pending")

    def __init__(self, slot, price, trough, buy_lamports):
        self.entry_slot = slot
        self.entry_price = price
        self.trough_price = trough
        self.peak_ret = 0.0
        self.banked_half = False
        self.buy_lamports = buy_lamports
        self.sell_pending = False


tapes = {}               # mint -> Tape, insertion ordered
positions = {}           # mint -> Position for mints we believe we hold
pending_buys = {}        # mint -> (lamports, trough_price)
done_coins = set()       # mints with a completed >=0.01 SOL round trip
loss_streak = 0
pause_until = -1
first_slot = None


def _price(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def _observe(batch):
    """Fold this batch's events into tapes; return touched mints in order."""
    touched, seen = [], set()
    for e in batch["events"]:
        mint = e["mint"]
        tape = tapes.get(mint)
        if tape is None:
            tape = tapes[mint] = Tape(e["slot"])
        if e["event"] != "TradeEvent":
            continue
        vt = int(e["virtual_token_reserves"])
        if vt <= 0:
            continue
        price = int(e["virtual_quote_reserves"]) / vt
        if price > tape.peak_price:
            tape.peak_price = price
        sol = int(e.get("sol_amount") or e.get("quote_amount") or 0)
        signed = sol if e.get("is_buy") else -sol
        tape.obs.append((e["slot"], price, signed, e.get("user") or ""))
        if mint not in seen:
            seen.add(mint)
            touched.append(mint)
    return touched


def _window(tape, lo_slot, hi_slot):
    return [o for o in tape.obs if lo_slot < o[0] <= hi_slot]


def _flow(obs):
    buy = sum(o[2] for o in obs if o[2] > 0)
    sell = -sum(o[2] for o in obs if o[2] < 0)
    return buy, sell


def _dip_signal(tape, slot, relaxed):
    """Score a stabilised dip, or return None. Higher is a cleaner setup."""
    if tape.peak_price <= 0 or not tape.obs:
        return None
    age = slot - tape.first_slot
    min_age = 450 if relaxed else MIN_AGE_SLOTS
    if age < min_age or age > MAX_AGE_SLOTS:
        return None
    price = tape.obs[-1][1]
    dip = 1.0 - price / tape.peak_price
    min_dip = 0.16 if relaxed else MIN_DIP
    if dip < min_dip or dip > MAX_DIP:
        return None
    stable = _window(tape, slot - STABLE_SLOTS, slot)
    if len(stable) < (5 if relaxed else MIN_TRADES_STABLE):
        return None
    prices = [o[1] for o in stable]
    trough = min(prices)
    recent = [o[1] for o in stable if o[0] > slot - MIN_TROUGH_AGE]
    earlier = [o[1] for o in stable if o[0] <= slot - MIN_TROUGH_AGE]
    if earlier and min(recent) < min(earlier) * 0.995:
        return None  # still printing new lows: a falling knife, not a dip
    if max(prices) / trough - 1.0 > MAX_STABLE_RANGE:
        return None
    stable_ret = prices[-1] / prices[0] - 1.0
    if stable_ret < MIN_STABLE_RET or stable_ret > MAX_STABLE_RET:
        return None
    buy_vol, sell_vol = _flow(stable)
    total = buy_vol + sell_vol
    if total <= 0:
        return None
    buy_share = buy_vol / total
    if buy_share < (0.50 if relaxed else MIN_BUY_SHARE):
        return None
    buyers = {o[3] for o in stable if o[2] > 0 and o[3]}
    if len(buyers) < (3 if relaxed else MIN_DISTINCT_BUYERS):
        return None
    if max(abs(o[2]) for o in stable) / total > MAX_BIGGEST_SHARE:
        return None
    # Sell exhaustion: the prior window should have carried heavier selling.
    _, prior_sell = _flow(_window(tape, slot - STABLE_SLOTS - PRIOR_SLOTS,
                                   slot - STABLE_SLOTS))
    if prior_sell > 0 and sell_vol > prior_sell * 1.15 and not relaxed:
        return None
    score = dip + buy_share + min(len(buyers), 12) / 40.0
    return score, dip, trough


def _equity(state):
    total = state.cash
    for mint, holding in state.positions.items():
        price = _price(state.curves.get(mint))
        if price is not None:
            total += int(holding.token_amount * price * 0.9875)
    return total


def _sync(state, batch):
    """Reconcile our book with fills and the account in this batch."""
    global loss_streak, pause_until
    for f in batch["fills"]:
        mint = f.get("mint")
        if f.get("side") == "buy" and mint in pending_buys:
            lamports, trough = pending_buys.pop(mint)
            if f.get("status") == "filled":
                price = _price(state.curves.get(mint)) or 0.0
                positions[mint] = Position(batch["slot"], price, trough, lamports)
        elif f.get("side") == "sell" and mint in positions:
            pos = positions[mint]
            pos.sell_pending = False
            if mint not in state.positions:
                # Fully closed: score the round trip for the guardrail.
                if pos.buy_lamports >= SOL // 100:
                    done_coins.add(mint)
                proceeds = int(f.get("quote_lamports") or f.get("sol_amount") or 0)
                if proceeds and proceeds < pos.buy_lamports * 0.98:
                    loss_streak += 1
                    if loss_streak >= LOSS_STREAK_PAUSE:
                        pause_until = batch["slot"] + PAUSE_SLOTS
                        loss_streak = 0
                elif proceeds:
                    loss_streak = 0
                del positions[mint]
    # Positions the harness closed for us (complete / flatten) just vanish.
    for mint in list(positions):
        if mint not in state.positions and mint not in pending_buys:
            if positions[mint].buy_lamports >= SOL // 100:
                done_coins.add(mint)
            del positions[mint]
    # Entry price from the account's own cost basis once it is visible.
    for mint, pos in positions.items():
        holding = state.positions.get(mint)
        if holding and holding.token_amount > 0 and holding.cost_lamports > 0:
            pos.entry_price = holding.cost_lamports / holding.token_amount


def _exit_orders(state, slot, budget):
    orders = []
    for mint in sorted(positions):
        if len(orders) >= budget:
            break
        pos = positions[mint]
        holding = state.positions.get(mint)
        curve = state.curves.get(mint)
        if holding is None or curve is None or curve.complete or pos.sell_pending:
            continue
        price = _price(curve)
        if price is None or pos.entry_price <= 0:
            continue
        ret = price / pos.entry_price - 1.0
        pos.peak_ret = max(pos.peak_ret, ret)
        tape = tapes.get(mint)
        recent = _window(tape, slot - 90, slot) if tape else []
        r_buy, r_sell = _flow(recent)
        flow_collapsed = (r_buy + r_sell > 0
                          and r_sell / (r_buy + r_sell) > FLOW_COLLAPSE_SHARE
                          and ret < 0)
        sell_all = (
            ret <= STOP_LOSS
            or ret >= FINAL_TAKE
            or slot - pos.entry_slot >= MAX_HOLD_SLOTS
            or (pos.trough_price > 0 and price < pos.trough_price * RENEWED_LOW)
            or flow_collapsed
            or (pos.banked_half and ret <= pos.peak_ret - TRAIL_GIVEBACK)
        )
        if sell_all:
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            pos.sell_pending = True
        elif not pos.banked_half and ret >= FIRST_TAKE:
            half = holding.token_amount // 2
            if half > 0:
                orders.append({"side": "sell", "mint": mint,
                               "token_amount": half,
                               "max_slippage_bps": SELL_SLIPPAGE_BPS})
                pos.banked_half = True
                pos.sell_pending = True
    return orders


def _relaxed(slot):
    """True when the 20-coin guardrail pace needs looser, smaller trades."""
    if first_slot is None or len(done_coins) >= GUARDRAIL_COINS:
        return False
    elapsed = slot - first_slot
    if elapsed < 4_000:
        return False
    in_flight = len(positions) + len(pending_buys)
    # Aim to be done by ~80% of the window, with headroom for rejects.
    needed_by_now = GUARDRAIL_COINS * elapsed / (WINDOW_SLOTS_TOTAL * 0.8)
    return len(done_coins) + in_flight < needed_by_now


def _entry_orders(state, slot, touched, budget):
    if slot < pause_until or budget <= 0:
        return []
    relaxed = _relaxed(slot)
    if (len(done_coins) >= GUARDRAIL_COINS
            and _equity(state) < KILL_EQUITY):
        return []  # guardrail banked and bleeding: sit in cash
    slots_free = MAX_CONCURRENT - state.committed_position_count()
    if slots_free <= 0:
        return []
    free = state.free_cash_lamports()
    tx = state.tx_fee_lamports()
    candidates = []
    for mint in touched:
        tape = tapes[mint]
        if tape.entered or mint in positions or mint in pending_buys:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        real_sol = curve.real_quote_reserves / SOL
        if real_sol < (12.0 if relaxed else MIN_REAL_SOL) or real_sol > MAX_REAL_SOL:
            continue
        signal = _dip_signal(tape, slot, relaxed)
        if signal is None:
            continue
        score, dip, trough = signal
        candidates.append((-score, mint, dip, trough))
    candidates.sort()
    orders = []
    for _neg_score, mint, dip, trough in candidates:
        if len(orders) >= budget or slots_free <= 0:
            break
        cap = state.max_buy_lamports(mint)
        stake = int(BASE_STAKE * (0.55 + dip))  # deeper clean dip, bigger bet
        if relaxed:
            stake = min(stake, int(0.08 * SOL))
        stake = min(stake, cap)
        if stake < MIN_STAKE or free < stake + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": stake,
                       "max_slippage_bps": BUY_SLIPPAGE_BPS})
        tapes[mint].entered = True
        pending_buys[mint] = (stake, trough)
        free -= stake + tx
        slots_free -= 1
    return orders


def on_batch(state, batch):
    """One batch in, orders out: exits first, then dip entries."""
    global first_slot
    slot = batch["slot"]
    if first_slot is None:
        first_slot = slot
    touched = _observe(batch)
    _sync(state, batch)
    budget = state.hello["caps"]["max_orders_per_batch"]
    orders = _exit_orders(state, slot, budget)
    orders += _entry_orders(state, slot, touched, budget - len(orders))
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
