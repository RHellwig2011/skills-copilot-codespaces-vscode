# Prop-firm (funded account) challenge research

*Simulated on SPY/QQQ daily OHLC, 1993 – 27 Nov 2026. One challenge is
started on every trading day. Leverage is chosen on attempts starting in
1994–2015 and judged on attempts starting in 2016 or later. Costs are 2 bps per
round trip. Attempts still open after 252 trading days count as not passed.*

## Rule sets simulated (check your firm's current rules)

| Format | Target | Max loss | Daily loss | Other |
|---|---|---|---|---|
| 2-step, static drawdown (FTMO-style) | P1 +10%, P2 +5% | 10% of start balance, static | 5% | min 4 trading days, overnight holds allowed |
| Futures combine (Topstep-style $50k) | +6% ($3k) | 4% ($2k) **end-of-day trailing**, stops trailing at start balance | 2% ($1k) | flat every night, best day ≤ 50% of profit |

## Results

### Futures combine: nothing testable beats luck by much

Every day-trading rule that can be built from daily bars (enter at the open,
exit at the close, with or without a 1-ATR stop) passed only **5–24%** of
attempts out-of-sample. The rules tried were: long every day, buying after a
weak close (IBS), and buying gap-downs with and without a trend filter. The
trailing drawdown combined with the 2% daily limit is what kills them.
Passing that format needs a genuine intraday edge. Free data only offers
about 2 years of hourly bars and 60 days of 5-minute bars, which is too
little to validate one honestly.

### 2-step static-drawdown: pass rate for **both phases**

| Strategy | Notional (P1/P2) | Pass, starts 1994–2015 | Pass, starts 2016–2026 | Median days to pass |
|---|---|---|---|---|
| Zero-edge baseline, SPY (luck) | 1.5× / 1.5× | 18% | 22% | 122 |
| Zero-edge baseline, QQQ (luck) | 1× / 1× | 18% | 34% | 179 |
| SPY buy & hold | 1× / 1× | 49% | 53% | 158 |
| SPY overnight hold (buy close, sell open) | 3× / 1.5× | 43% | 54% | 128 |
| QQQ buy & hold | 1× / 0.5× | 35% | 59% | 162 |
| **QQQ trend 200d hold** | **1× / 1×** | 36% | **68%** | 130 |
| QQQ trend 200d hold, flat weekends | 1× / 1× | 30% | 63% | 145 |
| QQQ trend 200d + vol-target 15% | 1.5× / 1× | 38% | 57% | 102 |
| IBS < 0.2 swing (SPY / QQQ) | 1.5× / 1× | 42% / 36% | 25% / 38% | 170–225 |

Notional 1× means positions worth 100% of the account balance. For example,
on a $100k account that's $100k of NAS100 CFD, or about 2 MNQ contracts at
current levels.

Notes:

* The edge roughly doubles the chance of passing compared with luck. Most of
  it is equity drift plus a trend filter that sidesteps bear markets, so it
  is a bet that the index keeps rising on average.
* **More leverage lowers the pass rate.** With a positive edge the odds
  depend on edge relative to variance, so the best leverage is the lowest
  that still reaches the target in a reasonable time. Above about 1.5× the
  pass rate falls quickly.
* Overlapping start dates make these percentages much less precise than they
  look. The 2016+ sample is roughly 11 years of one bull-leaning regime.
* Out of 16 strategy/ticker combinations, the QQQ trend hold had the highest
  2016+ pass rate (68%). Picking the best of 16 that way makes its
  out-of-sample number an optimistic estimate. On 1994–2015 starts it passed
  36%, about the middle of the pack.

## Recommendation

1. **Pick a 2-step static-drawdown evaluation over a trailing-drawdown futures
   combine,** unless you already have a proven intraday edge.
2. **Rule:** at each daily close, hold Nasdaq-100 (NAS100 CFD / MNQ / QQQ) at
   1× account notional if it closed above its 200-day SMA, otherwise hold
   nothing. Use the flat-weekends version if your firm bans weekend holds.
   Don't increase size to pass faster.
3. **Current state (27 Nov 2026 close):** QQQ is **4.7% below** its 200-day
   SMA and 21-day volatility is 48%. The rule is **flat**, so this is a bad
   moment to start a challenge with it. Wait for a close back above the
   average, and watch any inactivity rule your firm has.
4. Budget for failure. At a 35–65% pass rate, the expected cost of one funded
   account is the fee divided by the pass rate, so about 1.5–3 attempts.

Reproduce: `python3 prop.py` (per-phase table) and `python3 prop_combined.py`
(both phases).
