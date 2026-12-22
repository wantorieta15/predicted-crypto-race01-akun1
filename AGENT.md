# AGENT.md — Northwind Trend Crypto (predicted-crypto-race-01)

## Architecture

- `bot.py` — single-file, stdlib-only live bot. One invocation = one
  evaluation pass (cron every 15 minutes during the window):
  1. Fetch hourly closes for BTC/ETH/SOL from Kraken public OHLC
     (`XBTUSD`/`ETHUSD`/`SOLUSD`, interval=60, close = column index 4).
  2. Signal: basket 6h/24h returns + BTC vs EMA24 → regime
     strong (55%) / neutral (30%) / weak (0% cash).
  3. Live mode: `GET /v1/account` + `GET /v1/positions` on
     `https://api.predicted.gg` with `Authorization: Bearer $CT_API_KEY`.
  4. Risk exits first (stop-loss -1.2% of split start + cooldown,
     trailing lock +0.8%/0.5%, end-of-window lock after 11:00Z,
     no new orders after 11:45Z), then hysteresis-gated rebalance
     (≥10% of equity target shift).
  5. Orders: `POST /v1/orders`, market, gtc, `asset_class: "crypto"`,
     qty as decimal string; sells capped at held quantity, flatten
     uses exact `/v1/positions` quantity.
- `main.py` — sandbox entrypoint: copies `/bot/PREDICTED.json`
  (fallback `./PREDICTED.json`) to `/output/PREDICTED.json`
  (fallback `./output/…`), direct `open()` write + `chmod 0o644`.
- State lives outside the repo at `$BOT_STATE`
  (default `/tmp/northwind_bot_state.json`): monotonic order counter,
  current split, split-start equity, peak equity, cooldown flag.

## Wire checklist

- [ ] Bind: account bound to this entry via the bind-by-receipt flow
      (nonce `mf1:` …); receipt saved as `PREDICTED.json` by the
      finisher — never hand-written.
- [ ] Tagging: every order `client_order_id = mf1.<RACE_COMMIT8>.<n>`,
      `n` monotonic from the persistent state file; ≥80% of orders
      must carry the tag (this bot tags 100%).
- [ ] Fills gate: initial entry tranched into ≥12 tagged market
      orders so fills ≥ 10 inside the window.
- [ ] Crypto only: symbols restricted to BTC-USD / ETH-USD / SOL-USD.
- [ ] Window: 2026-12-22T12:00Z → 2026-12-23T12:00Z, splits at
      2026-12-23T00:00Z; flatten-to-lock after 11:00Z if above start;
      nothing new after 11:45Z.
- [ ] Score gate: MPPM gamma=10 must be > 0 to be paid; exposure caps
      (55/30/0) and risk exits exist to protect that.
- [ ] Dry run first: `python3 bot.py --dry-run` prints signal + plan
      from live Kraken data and sends nothing.
