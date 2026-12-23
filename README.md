# Northwind Trend Crypto

[![make.fun · predicted-crypto-race-01](https://make.fun/badge/predicted-crypto-race-01.svg)](https://make.fun/bounty/predicted-crypto-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)
[![rank](https://make.fun/badge/predicted-crypto-race-01/wantorieta15/predicted-crypto-race01-akun1/rank.svg)](https://make.fun/bounty/predicted-crypto-race-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)
[![reward](https://make.fun/badge/predicted-crypto-race-01/wantorieta15/predicted-crypto-race01-akun1/reward.svg)](https://make.fun/bounty/predicted-crypto-race-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-crypto-race-01)

![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Python 3.13](https://img.shields.io/badge/python-3.13-blue)
![Race window](https://img.shields.io/badge/race-2026--12--22T12%3A00Z%20%E2%86%92%202026--12--23T12%3A00Z-orange)

Live paper-trading bot for the Make Fun **predicted-crypto-race-01**
bounty: 24 hours of crypto trading on predicted.gg from a $100,000
paper account (2026-12-22T12:00Z → 2026-12-23T12:00Z, two 12-hour UTC
splits), scored by MPPM with gamma = 10.

## Strategy in one paragraph

Long-only momentum/trend-following on a BTC/ETH/SOL basket. Hourly
closes from Kraken's public OHLC feed produce a basket 6h/24h momentum
score plus a BTC-vs-EMA24 trend filter. Strong signal → 55% exposure
(BTC 30% / ETH 15% / SOL 10%); neutral → 30% (18/8/4); weak → cash.
Because gamma = 10 punishes variance roughly 9x harder than it rewards
equal gains, exposure is capped, rebalances need a ≥10%-of-equity
target shift (anti-churn hysteresis against the 0.1%/side fee), a
-1.2% split stop-loss flattens with cooldown, a trailing lock banks
gains after +0.8%, and the book is flattened after 11:00Z on the final
day if equity is above the start, locking in MPPM > 0. The initial
entry is split into 12+ tagged tranche orders (proportional fees make
tranching free) to clear the ≥10 fills gate. Full reasoning, numbers,
and honest limitations: see [strategy.md](strategy.md).

## Running it

Standard library only; Python 3.13 (also runs on 3.12).

Dry run — computes the signal and order plan from live Kraken data,
sends nothing, needs no key:

```bash
python3 bot.py --dry-run
```

Live pass — one rebalance evaluation (intended to be run by cron every
15 minutes during the race window):

```bash
export CT_API_KEY=...        # predicted.gg Bearer key for this account
export RACE_COMMIT8=........ # first 8 chars of this repo's entry commit
export BOT_STATE=/tmp/northwind_bot_state.json   # persistent state path
python3 bot.py
```

Environment variables:

| Variable       | Purpose                                                                 |
|----------------|-------------------------------------------------------------------------|
| `CT_API_KEY`   | Bearer key for `https://api.predicted.gg` (live mode only)              |
| `RACE_COMMIT8` | Entry commit prefix; every order is tagged `mf1.<RACE_COMMIT8>.<n>`     |
| `BOT_STATE`    | State file path (monotonic order counter, split bookkeeping, peak equity). Defaults to `/tmp/northwind_bot_state.json` so the repo itself never changes while racing. |

The bot reads `GET /v1/account` and `GET /v1/positions`, then posts
market orders to `POST /v1/orders` with `asset_class: "crypto"`,
`type: "market"`, `time_in_force: "gtc"`. Sells never exceed the held
quantity; a flatten uses the exact quantity reported by
`/v1/positions`.

## Files

- `bot.py` — the live bot (signal, sizing, risk exits, order tagging).
- `main.py` — sandbox entrypoint; copies the bound `PREDICTED.json`
  receipt to `/output/` for the checker.
- `strategy.md` — MPPM maths and design rationale.
- `AGENT.md` — architecture summary and wire checklist.
- `LICENSE` — MIT.
