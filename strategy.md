# Northwind Trend Crypto — strategy notes

Entry for Make Fun **predicted-crypto-race-01**: a live paper-trading bot
on predicted.gg, $100,000 starting equity, window
2026-12-22T12:00Z → 2026-12-23T12:00Z, scored in two 12-hour UTC splits
(midpoint 2026-12-23T00:00Z). Crypto only (BTC/ETH/SOL), 0.1% fee per
side, at least 10 fills in the window, at least 80% of orders tagged
`mf1.<commit8>.<n>`, and the score must be positive to be paid.

## The score decides the sizing: MPPM with gamma = 10

The race is scored with the Manipulation-Proof Performance Measure
(MPPM, Goetzmann et al.) at risk-aversion gamma = 10, annualised:

    MPPM = (1 / (1 - gamma)) * ln( mean( (1 + r_t)^(1 - gamma) ) ) * periods_per_year

With gamma = 10 the exponent is -9, so the mean is dominated by the
*worst* periods: a single -1% period contributes (0.99)^-9 ≈ 1.095 to
the average, while a +1% period only contributes (1.01)^-9 ≈ 0.914.
Losses are weighted roughly 9x more than equal-sized gains at the
margin. A useful approximation is the certainty-equivalent form

    MPPM ≈ mu - (gamma / 2) * sigma^2  =  mu - 5 * sigma^2      (per period)

annualised by the number of periods. Concretely, over a 12-hour split
there are 8,760/12 = 730 such periods in a year, so even a modest
per-split volatility is multiplied hard. If the book runs at 55%
exposure to a basket with ~0.9% hourly volatility, the split-level
sigma is roughly 0.55 * 0.9% * sqrt(12) ≈ 1.7%, and the variance
penalty is about 5 * (0.017)^2 ≈ 0.15% per split before annualising —
already comparable to the entire expected drift of a decent trend day.
At 100% exposure sigma roughly doubles and the penalty roughly
quadruples (~0.5%/split), which no plausible 24-hour crypto drift
reliably beats. That is the whole design constraint: **buy drift only
when the trend signal is actually positive, cap exposure, and get out
of the way otherwise.** Cash scores exactly 0, and 0 beats a negative
MPPM — but only a positive MPPM is paid, so pure cash is a floor, not
a strategy.

## Signal

Hourly closes for BTC/ETH/SOL come from Kraken's public OHLC endpoint
(predicted.gg serves no quotes). From those closes the bot computes,
per symbol, the 6h and 24h returns and a 24-period EMA, then averages
the returns into a basket score. Three regimes:

| Regime  | Condition                              | Target exposure |
|---------|----------------------------------------|-----------------|
| strong  | basket 6h return > 0 **and** BTC > EMA24 | 55% (BTC 30 / ETH 15 / SOL 10) |
| neutral | basket 6h return > -1%                 | 30% (BTC 18 / ETH 8 / SOL 4)   |
| weak    | otherwise                              | 0% (cash)                      |

The 6h basket return is the fast trigger; the BTC-vs-EMA24 check is
the trend filter that stops the bot from buying a one-hour bounce
inside a downtrend. The neutral 30% tier exists because MPPM > 0
needs *some* drift: sitting in cash through a flat-to-slightly-up day
scores 0 and earns nothing, while 30% exposure keeps the variance
penalty at roughly (0.30/0.55)^2 ≈ 30% of the strong-tier penalty.
BTC carries the largest weight in both tiers because it has the
lowest volatility of the three; SOL is capped at 10%/4% because its
hourly sigma is typically 1.5–2x BTC's, and under gamma = 10 that
extra variance is priced brutally.

## Fees and churn control

The fee is 0.1% per side, proportional to notional. Entering the
strong tier costs 0.55 * 0.1% ≈ 0.055% of equity ($55 on $100k);
a full round trip is ~0.11%. That is small next to the variance
penalty but large next to a quiet day's drift, so the bot refuses to
churn:

- **Hysteresis band:** after the initial entry, a rebalance only
  happens if the target book differs from the current book by at
  least 10% of equity in total. Regime flips strong↔neutral move
  25% of equity and do trade; price drift alone almost never does.
- **Evaluation cadence:** the bot is run every 15 minutes by cron and
  usually does nothing — it recomputes the signal, checks the risk
  exits, and holds.
- **Tranching is free:** because the fee is proportional, splitting
  the initial entry into 12+ tagged market orders costs exactly the
  same as one order, and it satisfies the ≥10 fills gate with margin.
  Tranches are allocated pro-rata to the target weights.

## Risk exits

Three hard rules, checked before any rebalance:

1. **Stop-loss:** equity at or below -1.2% of the split's starting
   equity → flatten everything (exact held quantities from
   `/v1/positions`, never more) and stay in cash until the next split.
   At 55% exposure a -1.2% equity loss means the basket fell ~2.2%;
   with gamma = 10 the MPPM damage from letting that run to -2.5%
   equity is far worse than the certain cost of exiting. The
   cooldown prevents re-entering the same falling split.
2. **Trailing lock:** once the split's peak equity is at least +0.8%
   above its start, a 0.5% drawdown from that peak flattens the book.
   This converts a good split into a banked positive MPPM instead of
   donating it back to variance.
3. **End-of-window lock:** after 2026-12-23T11:00Z, if equity is
   above the $100,000 start, flatten to lock in MPPM > 0 rather than
   risk a final-hour reversal; no new orders at all after 11:45Z.

## Honest limitations

- **No edge is guaranteed.** 6h/24h momentum on three majors is a
  weak, well-known signal; over a single 24-hour window the outcome
  is dominated by whether crypto trends or chops that day. The sizing
  is designed so that being wrong costs a small, bounded amount of
  MPPM rather than a catastrophic one.
- **Price source mismatch:** signals come from Kraken spot while fills
  happen on predicted.gg paper prices; small basis differences mean
  realised fills can differ slightly from the plan.
- **Hourly bars, 15-minute polling:** the bot cannot react inside the
  hour to a flash move; the stop-loss is only as fast as the cron.
- **Long-only, no leverage, no shorts:** in a down day the best this
  bot can do is 0 (cash). A shorting competitor can score positive
  where Northwind cannot.
- **MPPM > 0 is necessary, not sufficient:** ranking is relative, so
  a small positive score may still finish below the pay line.
