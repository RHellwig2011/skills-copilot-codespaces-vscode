# Strategy research: what actually holds up

*Data through 30 Nov 2026 (ETFs) and Sep 2026 (Ken French). All results are
backtests and do not include taxes.*

## TL;DR

1. **No strategy tested here beats simply holding SPY on return.** Over the
   2016–2026 out-of-sample decade, SPY's Sharpe ratio (0.71) was not beaten by
   any variant whose parameters were chosen on in-sample data.
2. **The edge that does hold up is crash protection.** A 200-day trend filter,
   with or without volatility targeting, cut the worst drawdown from −55% to
   about −17% on ETFs and from −84% to about −46% over a century. Sharpe stayed
   the same or rose slightly. The price is roughly 1–3% a year of CAGR in bull
   markets.
3. **Industry/sector momentum is a real but small effect.** It beat equal-weight
   industries in all four 25-year eras since 1927, by about 2%/yr. That is too
   small to show up reliably in 25 years of sector-ETF data, which is consistent
   with the `Momentum_Strategy_Review` finding.
4. **Parameter optimisation does not survive out-of-sample.** In the
   higher-turnover families, the in-sample-best variant usually landed near or
   below the out-of-sample median (see the table below). Use simple rules with
   fixed parameters.

## Recommended strategies (parameters fixed in advance, not tuned)

| Strategy | Rule (checked at month-end close, traded next day) |
|---|---|
| **SPY Trend + VolTgt** | If SPY > 200-day SMA, hold SPY at weight `min(1, 12% / 21-day realised vol)` and put the rest in T-bills. Otherwise hold 100% T-bills. |
| **Sector Mom + Trend** | If SPY > 200-day SMA, hold the top 3 of 9 SPDR sectors by 12-1 momentum, 1/3 each. Otherwise hold T-bills. |
| **GTAA-5** | 20% slots in SPY, EFA, IEF, VNQ and DBC. Each slot holds its ETF only while it is above its 10-month SMA, otherwise T-bills. |
| **Core Blend** | 1/3 in each of the above, rebalanced monthly. |

### ETF results, Apr 2007 – Nov 2026 (5 bps/side, 1-day execution lag)

| | CAGR | Vol | Sharpe | Max DD | Calmar | Worst year | Turnover/yr |
|---|---|---|---|---|---|---|---|
| SPY buy & hold | 10.7% | 19.7% | 0.54 | −55.2% | 0.19 | −36.8% | 0.0 |
| 60/40 SPY/IEF | 8.1% | 11.0% | **0.62** | −32.2% | 0.25 | −17.7% | 0.3 |
| EqW 9 sectors | 10.3% | 18.7% | 0.54 | −53.3% | 0.19 | −35.2% | 0.4 |
| Sector Mom + Trend | 8.4% | 13.8% | 0.55 | −22.9% | 0.37 | −10.9% | 5.3 |
| **SPY Trend + VolTgt** | 7.7% | 11.0% | 0.59 | **−16.8%** | **0.46** | −11.3% | 1.9 |
| GTAA-5 | 4.5% | 8.0% | 0.40 | −14.5% | 0.31 | −5.4% | 2.0 |
| Core Blend | 6.9% | 10.2% | 0.56 | −15.9% | 0.44 | −7.1% | 3.1 |

Out-of-sample only (2016 – Nov 2026): SPY 14.3% CAGR / 0.71 Sharpe / −33.7% DD;
SPY Trend+VolTgt 8.4% / 0.58 / −16.8%; Core Blend 7.5% / 0.55 / −14.9%.
Doubling costs to 10 bps barely changes anything. At 20 bps, Sector Mom +
Trend loses about 0.8%/yr.

![ETF backtest](results/etf_final.png)

### Century check, Ken French data 1927–2026 (10 bps/side)

| Sharpe by era | 1927–50 | 1951–75 | 1976–2000 | 2001–26 | All |
|---|---|---|---|---|---|
| US market buy & hold | 0.34 | 0.56 | 0.61 | 0.47 | 0.46 |
| Market 200d trend | 0.38 | 0.79 | 0.45 | 0.62 | 0.51 |
| Market vol-target 12% | 0.43 | 0.60 | 0.60 | 0.52 | 0.53 |
| Market trend + vol-target 12% | 0.49 | 0.75 | 0.43 | 0.61 | 0.55 |
| EqW 10 industries | 0.35 | 0.55 | 0.66 | 0.56 | 0.48 |
| Industry momentum top 3 | 0.48 | 0.62 | 0.68 | 0.61 | 0.57 |
| **Industry momentum top 3 + trend** | 0.59 | 0.69 | 0.51 | **0.74** | **0.61** |

Max drawdown over the whole century: market −84%, industry momentum + trend
−44%, market trend + vol-target −46%. The trend filter's weak era was
1976–2000, a long bull market with the 1987 crash happening faster than a
200-day average can react.

![Century check](results/century.png)

## How the testing was done (and what was ruled out)

* **Universe:** 24 liquid ETFs (US/intl equity, 9 sectors, Treasuries, credit,
  TIPS, gold, commodities, REITs). ETFs are never delisted, so there is no
  survivorship bias. That bias was the HIGH-severity flaw in the earlier 934-stock
  backtest, which showed 28.5% CAGR.
* **Execution:** signals use the close of the signal day and fill at the
  *next* day's close. Weights drift between rebalances. Costs are charged on
  actual turnover. Idle money earns the 13-week T-bill rate (`^IRX`).
* **Split:** parameters were picked on data through 2015 and judged on 2016+.
  **67 variants in 8 families** were tested. With that many tries, the best
  in-sample number is expected to be inflated.

| Family | Variants | In-sample pick | IS Sharpe → OOS | OOS range across family |
|---|---|---|---|---|
| SPY trend filter | 8 | 150d SMA → IEF | 0.86 → 0.64 | 0.47 – 0.71 |
| Dual momentum (SPY/EFA→IEF) | 4 | 3-month | 0.78 → 0.61 | 0.28 – 0.61 |
| Sector rotation | 12 | top4 12-1 + trend | 0.78 → **0.38** | 0.34 – 0.64 |
| Multi-asset rotation | 24 | top3 12-1 inv-vol | 0.82 → **0.48** | 0.32 – 0.77 |
| Risk parity (7 assets) | 3 | 10% vol target | 0.73 → 0.46 | 0.46 – 0.47 |
| SPY vol targeting | 6 | 10%, 21d | 0.50 → 0.72 | 0.62 – 0.73 |
| GTAA-5 | 3 | 12m SMA | 0.39 → 0.50 | 0.50 – 0.53 |
| RSI(2) dip-buying | 3 | < 15 | 0.60 → 0.53 | 0.31 – 0.53 |

Risk parity and bond-heavy rules were hurt by the 2022 stock/bond sell-off.
Short-term RSI(2) dip-buying worked but turns over 20+ times a year and spends
most of its time in cash.

## Caveats

* Sharpe differences of under about 0.15 are within noise for a 20-year sample
  (standard error ≈ 0.2). The century-long consistency is the stronger evidence.
* Trend filters whipsaw: 2015, 2018 and 2023 were poor years. Expect to lag a
  rising market for months at a time.
* No taxes. Monthly-rebalanced strategies realise short-term gains in a
  taxable account, so they fit better in an IRA.
* Pre-1960 data is less reliable, and costs then were far higher than 10 bps.

## Reproduce

```bash
pip install yfinance pandas numpy matplotlib
cd trading
python3 research.py         # 67 variants, IS/OOS → results/variants.csv
python3 french_research.py  # century tests → results/french_eras.csv
python3 final.py            # final candidates, costs, correlations
python3 charts.py           # results/*.png
python3 signals.py          # current holdings for each final strategy
```
