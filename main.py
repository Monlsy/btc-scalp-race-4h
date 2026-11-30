"""BTC 1-minute scalp bot for make.fun btc-race-4h-20261129-1500.

Strategy (backtested on the kit's frozen 24h dev window, 1440 bars):
  * Dip-bounce scalps, the edge. When flat, buy when the close dips at least
    12 bps below its 10-bar EMA *and* ticks up from the previous close (the
    uptick confirms the bounce has started; without it the same entries lose
    money on this data). Target is 100% of equity, built in $100 slices, one
    order per bar. Exit at +80 bps take-profit, -25 bps stop-loss, or after
    120 bars, whichever comes first; exits are sold in $110 slices so every
    sale stays above the $100 minimum notional, the last slice emptying the
    position.
  * Activity floor. The race requires at least 20 trades in 4 hours, and
    genuine dip signals are rare (only a handful a day), so when the bot has
    been idle it takes minimal $100 probe scalps: at most 12 trades per
    trailing 120 bars, at least 10 bars since the last trade, exiting at
    +10 bps, -15 bps, or after 8 bars. Each probe costs about $0.13 in fees
    and slippage, a small, bounded premium for staying active.
  * No momentum entries: 30/60-minute momentum and EMA crosses were tested
    and lose money after costs on the dev window, so the bot never chases a
    rally; it only buys dips.

Execution notes. Orders decided on a bar fill at the next bar's open, so the
bot sizes against the latest close's pool depth and caps slippage at 300 bps
(the largest 1-minute move in the dev window is about 102 bps). Only the
standard library is used, there is no network access, no wall clock and no
randomness: the EMA is float64 over the closes seen, so two runs on the same
bars produce the same orders byte for byte.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"

# --- strategy constants (bps unless noted) ---
EMA_SPAN = 10
DIP_BPS = 12            # entry: close this far below the 10-bar EMA
TAKE_PROFIT_BPS = 80    # exit a dip position this far above its fill price
STOP_LOSS_BPS = 25      # exit a dip position this far below its fill price
MAX_HOLD_BARS = 120     # exit a dip position after this many bars
BUY_SLICE_UNITS = 100_000_000   # $100 per buy order (the minimum notional)
SELL_SLICE_UNITS = 110_000_000  # $110 per sell order (margin over the minimum)
MAX_SLIPPAGE_BPS = 300

# --- activity floor (probe scalps while idle) ---
PACE_WINDOW_BARS = 120
PACE_MAX_TRADES = 12
PACE_MIN_GAP_BARS = 10
PROBE_UNITS = 100_000_000       # $100 per probe
PROBE_TAKE_PROFIT_BPS = 10
PROBE_STOP_LOSS_BPS = 15
PROBE_MAX_HOLD_BARS = 8


class Bot:
    def __init__(self):
        self.closes = []          # closes seen, in USDC (float), oldest first
        self.prev_close = None
        self.ema = None           # 10-bar EMA of closes, once seeded
        self._ema_warm = []       # closes collected until the EMA seeds
        self.entry_price = None   # qty-weighted fill price of the open position
        self.entry_qty = 0        # qty (raw units) the entry price averages over
        self.entry_bar = -1       # bar index of the first fill of the position
        self.target_units = 0     # absolute dollar target for the position, micro-USDC
        self.probe = False        # whether the open position is a probe scalp
        self.trade_bars = []      # bar indices where an order of ours filled
        self.bar_index = -1       # bars seen so far (0-based)

    # -- indicator ---------------------------------------------------------
    def _push_close(self, close):
        self.closes.append(close)
        if self.ema is None:
            self._ema_warm.append(close)
            if len(self._ema_warm) == EMA_SPAN:
                self.ema = sum(self._ema_warm) / EMA_SPAN
        else:
            self.ema += (2.0 / (EMA_SPAN + 1)) * (close - self.ema)

    # -- fills -------------------------------------------------------------
    def _apply_fills(self, batch):
        for fill in batch.get("fills", []):
            if fill.get("symbol") != SYMBOL or fill.get("status") != "filled":
                continue
            self.trade_bars.append(self.bar_index)
            if fill.get("side") == "buy":
                qty = int(fill["qty"])
                price = int(fill["price"])
                if self.entry_qty == 0:
                    self.entry_price = price
                    self.entry_bar = self.bar_index
                    self.entry_qty = qty
                else:
                    total = self.entry_price * self.entry_qty + price * qty
                    self.entry_qty += qty
                    self.entry_price = total // self.entry_qty
            elif fill.get("side") == "sell":
                qty = int(fill["qty"])
                self.entry_qty -= qty
                if self.entry_qty <= 0:
                    self.entry_qty = 0
                    self.entry_price = None
                    self.entry_bar = -1
                    self.probe = False

    # -- main decision ------------------------------------------------------
    def on_batch(self, state, batch):
        bars = batch.get("bars", [])
        bar = None
        for candidate in bars:
            if candidate.get("symbol") == SYMBOL:
                bar = candidate
                break
        self._apply_fills(batch)
        if bar is None:
            # No bar for our symbol this minute: nothing new to decide on.
            return []
        self.bar_index += 1
        close = int(bar["c"]) / 100000.0
        self._push_close(close)
        if self.ema is None:
            self.prev_close = close
            return []

        held = state.positions.get(SYMBOL)
        held_qty = held.qty if held is not None else 0
        cash = state.cash
        equity = state.equity

        # If no position is held, clear entry tracking. A nonzero target is
        # kept: it means we are still building (or a buy was rejected) and
        # the slices retry on the following bars.
        if held_qty == 0:
            self.entry_price = None
            self.entry_qty = 0
            self.entry_bar = -1
            self.probe = False

        # Fallback if a buy fill was missed: anchor exits to this close.
        entry_price = self.entry_price
        if held_qty > 0 and entry_price is None:
            entry_price = int(bar["c"])
            self.entry_price = entry_price
            self.entry_bar = self.bar_index

        dip_bps = (close - self.ema) / self.ema * 10000.0
        uptick = self.prev_close is not None and close > self.prev_close

        if held_qty == 0 and self.target_units == 0:
            # Flat: look for a dip entry, else a probe scalp when idle.
            if dip_bps <= -DIP_BPS and uptick:
                self.target_units = equity
                self.probe = False
            else:
                recent = [t for t in self.trade_bars if t > self.bar_index - PACE_WINDOW_BARS]
                last_trade = self.trade_bars[-1] if self.trade_bars else -10**9
                if (len(recent) < PACE_MAX_TRADES
                        and self.bar_index - last_trade >= PACE_MIN_GAP_BARS):
                    self.target_units = PROBE_UNITS
                    self.probe = True
        elif held_qty > 0:
            # Holding: check exits against the fill price.
            entry_usd = entry_price / 100000.0
            ret_bps = (close - entry_usd) / entry_usd * 10000.0
            hold = self.bar_index - self.entry_bar
            take_profit = PROBE_TAKE_PROFIT_BPS if self.probe else TAKE_PROFIT_BPS
            stop_loss = PROBE_STOP_LOSS_BPS if self.probe else STOP_LOSS_BPS
            max_hold = PROBE_MAX_HOLD_BARS if self.probe else MAX_HOLD_BARS
            if ret_bps >= take_profit or ret_bps <= -stop_loss or hold >= max_hold:
                self.target_units = 0

        self.prev_close = close

        # -- sliced execution toward the target, one order per bar ----------
        cur_value = state.value(SYMBOL, held_qty) if held_qty else 0
        if self.target_units == 0 and held_qty > 0:
            # Exiting: sell a slice every bar; the last slice empties the
            # position, which the minimum notional allows at any size.
            qty = self._qty_for_value(state, close, SELL_SLICE_UNITS)
            if qty > held_qty:
                qty = held_qty
            if qty > 0:
                return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
            return []
        diff = self.target_units - cur_value
        if diff >= BUY_SLICE_UNITS:
            amount = diff
            if amount > BUY_SLICE_UNITS:
                amount = BUY_SLICE_UNITS
            if amount > cash:
                amount = cash
            if amount >= BUY_SLICE_UNITS:
                return [{"side": "buy", "symbol": SYMBOL,
                         "notional_quote_units": amount,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
            # Cannot afford even one slice: drop the target.
            self.target_units = 0
            self.probe = False
        elif diff <= -SELL_SLICE_UNITS:
            qty = self._qty_for_value(state, close, SELL_SLICE_UNITS)
            if qty > held_qty:
                qty = held_qty
            remaining_value = state.value(SYMBOL, held_qty - qty) if held_qty > qty else 0
            if remaining_value < BUY_SLICE_UNITS:
                qty = held_qty
            if qty > 0:
                return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        return []

    @staticmethod
    def _qty_for_value(state, close_usd, value_units):
        """Raw qty worth about value_units at close_usd (truncated)."""
        symbol = state.symbols[SYMBOL]
        price = int(round(close_usd * 100000.0))
        if price <= 0:
            return 0
        return (value_units * 10 ** (symbol["qty_scale"] + symbol["price_scale"])
                // (price * 10 ** state.hello["capital"]["quote_scale"]))


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
