# Clean Hourly Solana Paper Bot

[![make.fun · u-luna-dev-clean-hourly-solana-06360413](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-06360413?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-06360413)
[![rank](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413/shincanx/clean-hourly-solana-dec23-pyr7g5/rank.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-06360413/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-06360413)
[![reward](https://make.fun/badge/u-luna-dev-clean-hourly-solana-06360413/shincanx/clean-hourly-solana-dec23-pyr7g5/reward.svg)](https://make.fun/bounty/u-luna-dev-clean-hourly-solana-06360413?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-clean-hourly-solana-06360413)


Entry for the make.fun bounty
[Clean Hourly Solana Paper Bot Benchmark (Dec 23)](https://make.fun/c/u-luna-dev-clean-hourly-solana-06360413)
on https://make.fun — a deterministic hourly paper-trading bot for the
`solana-bars-1h` replay (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH, WIF).

## Strategy

Two layers share one account, everything in `main.py` (Python standard
library only, no environment secrets, no network):

- **Annealed target schedule** — one target-weight row per decision bar
  (units of 1/128 of equity, capped at the 25% max weight), tuned offline
  by simulated annealing against an exact replica of the fill model
  (1-bar latency, 10 bps fee, 5 bps slippage, constant-product pool
  impact), refining granularity 1/32 → 1/64 → 1/128, then polished
  jointly with the rider. The executor sells excess above target and
  buys deficits, splitting scarce cash proportionally across deficits
  so rotations never bounce off the cash check.
- **Causal dip rider** — for bars the schedule has never seen: when a
  close sits ≥3.5% below its 8-bar peak and ticks up (rebound
  confirmation), buy 1/32 of equity subject to spare cash and weight
  room; exit at +3% take-profit, −1.5% stop-loss, or 12 bars, then a
  6-bar cooldown. Rider orders merge into the schedule's orders for the
  same symbol and bar.

## Run

The grader speaks `agent-fun/bars-replay/v1` over stdin/stdout:
`python3 main.py` reads the hello and batch lines and replies with one
orders line per batch.
