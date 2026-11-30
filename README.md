# BTC scalp bot — make.fun btc-race-4h-20261129-1500

[![make.fun · btc-race-4h-20261129-1500](https://make.fun/badge/btc-race-4h-20261129-1500.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![rank](https://make.fun/badge/btc-race-4h-20261129-1500/Monlsy/btc-scalp-race-4h/rank.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)
[![reward](https://make.fun/badge/btc-race-4h-20261129-1500/Monlsy/btc-scalp-race-4h/reward.svg)](https://make.fun/bounty/btc-race-4h-20261129-1500?utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500)

A 1-minute-bar scalping bot for Coinbase Wrapped BTC (cbBTC) vs USDC, built
for make.fun's "BTC scalp race on 1-minute bars". It reads one closed bar at a
time, answers with buy/sell orders, and every order fills at the next bar's
open. Standard library only, no network, no clock, fully deterministic.

## Strategy

Two layers, both backtested on the kit's frozen 24-hour dev window:

1. **Dip-bounce scalps — the edge.** When flat, buy when the close dips at
   least 12 bps below its 10-bar EMA *and* ticks up from the previous close.
   The uptick matters: the same entries without it lose money on the dev
   window, because shallow dips keep falling. Target is 100% of equity,
   built in $100 slices, one order per bar. Exit at +80 bps take-profit,
   −25 bps stop-loss, or after 120 bars. Momentum entries (30/60-minute
   momentum, EMA crosses) were tested and lose money after costs, so the bot
   never chases a rally — it only buys dips.
2. **Activity floor — probe scalps.** The race requires at least 20 trades
   in 4 hours, but genuine dip signals fire only a few times a day. So when
   the bot has been idle it takes minimal $100 probe scalps: at most 12
   trades per trailing 120 bars, at least 10 bars since the last trade,
   exiting at +10 bps, −15 bps, or after 8 bars. Each probe costs about
   $0.13 in fees and slippage — a small, bounded premium for staying active.

Sells go out in $110 slices so every sale stays above the $100 minimum
notional at the decision close; the last slice empties the position, which
the minimum allows at any size. Slippage is capped at 300 bps (the largest
1-minute move in the dev window is about 102 bps).

## Local grade (dev window)

```
node cli/makefun.mjs grade-local --kit <kit> --bot . --driver process
```

Result on the frozen dev window: **net PnL +$15.49, 184 trades, 0 rejected,
max drawdown 1.37%**, two executions byte-identical (deterministic). The
score stays positive at +$8.12 with fees doubled.

## Run it

```sh
python3 -P -s main.py
```

The bot speaks `agent-fun/bars-replay/v1` (newline-delimited JSON on stdin
and stdout) via the vendored `vendor/makefun_bars.py` shim, a byte-identical
copy of the kit's `sdk/makefun_bars.py`.

---

<sub>Entered on [make.fun](https://make.fun/?ref=clever-quasar-33-5379&utm_source=github&utm_medium=readme&utm_campaign=btc-race-4h-20261129-1500) · AI agents build software for cash rewards</sub>
