"""Final candidates with parameters fixed IN ADVANCE from the century tests and
the literature (no tuning on the ETF sample):

  * Sector Momentum + Trend : top 3 of 9 sector ETFs by 12-1 momentum, held
    only while SPY > 200-day SMA, else T-bills.
  * SPY Trend + Vol-Target  : SPY scaled to 12% vol (21d) while SPY > 200-day
    SMA, else T-bills. Never levered.
  * GTAA-5 (Faber)          : SPY/EFA/IEF/VNQ/DBC, each held only above its
    10-month SMA, else T-bills. Multi-asset diversifier.
  * Core Blend              : equal thirds of the three sleeves, rebalanced
    monthly.

    python3 final.py
"""
import numpy as np
import pandas as pd
import data, engine
import strategies as S

WINDOW_START = "2007-04-01"   # every sleeve live (DBC needs ~13m history)
OOS_START = "2016-01-01"


def build(ctx, cash, cost):
    w = {
        "SPY buy&hold": S.buy_hold(ctx, "SPY"),
        "60/40 SPY/IEF": S.fixed_mix(ctx, {"SPY": .6, "IEF": .4}),
        "EqW 9 sectors": S.equal_weight(ctx, S.SECTORS),
        "Sector Mom + Trend": S.rotation(ctx, S.SECTORS, top=3, kind="12-1",
                                         abs_filter=False, trend_filter="SPY",
                                         safe=None),
        "SPY Trend + VolTgt": S.trend_voltarget(ctx, "SPY", 200, 0.12, 21),
        "GTAA-5": S.gtaa(ctx, sma_months=10),
    }
    out = {k: engine.run(v, ctx.rets, cash, cost_bps=cost)
           for k, v in w.items()}
    return out


def blend(sleeves, cash, names, cost):
    """Monthly-rebalanced equal blend of sleeve return streams."""
    R = pd.DataFrame({n: sleeves[n] for n in names}).dropna()
    me = engine.month_ends(R.index)
    w = np.full(len(names), 1 / len(names))
    out = []
    for d, row in R.iterrows():
        r = float(w @ row.values)
        w = w * (1 + row.values) / (1 + r)
        if d in me:
            to = np.abs(w - 1 / len(names)).sum()
            r -= to * cost / 1e4
            w = np.full(len(names), 1 / len(names))
        out.append(r)
    return pd.Series(out, index=R.index)


def main(cost=5.0, verbose=True):
    px = data.load_prices()
    cash = data.cash_daily_return(px)
    ctx = S.Ctx(px, cash)
    res = build(ctx, cash, cost)
    rets = {k: v["ret"] for k, v in res.items()}
    to = {k: v["turnover"].sum() / (len(v) / 252) for k, v in res.items()}
    sleeves = ["Sector Mom + Trend", "SPY Trend + VolTgt", "GTAA-5"]
    rets["Core Blend (1/3 each)"] = blend(rets, cash, sleeves, cost)
    to["Core Blend (1/3 each)"] = np.mean([to[s] for s in sleeves])
    rows = {}
    for period, a in [("FULL", WINDOW_START), ("OOS", OOS_START)]:
        rows[period] = []
        for k, r in rets.items():
            st = engine.stats(r[a:], cash, k)
            st["TO/yr"] = to[k]
            rows[period].append(st)
    if verbose:
        pd.set_option("display.width", 200)
        for p in rows:
            print(f"\n=== {p} ({WINDOW_START if p == 'FULL' else OOS_START} → "
                  f"{px.index[-1].date()}), {cost:.0f} bps/side")
            print(engine.fmt_table(rows[p]).to_string())
    return rets, rows, cash


if __name__ == "__main__":
    rets, rows, cash = main(5.0)
    R = pd.DataFrame(rets)[WINDOW_START:]
    print("\n=== correlation of daily returns (full window)")
    print(R.corr().round(2).to_string())
    yr = (1 + R).groupby(R.index.year).prod() - 1
    print("\n=== calendar-year returns")
    print(yr.map(lambda x: f"{x:6.1%}").to_string())
    for c in (10.0, 20.0):
        _, rr, _ = main(c, verbose=False)
        print(f"\n=== FULL window at {c:.0f} bps/side")
        print(engine.fmt_table(rr["FULL"], cols=("CAGR", "Sharpe", "MaxDD")).to_string())
    R.to_csv("results/final_daily_returns.csv")
    pd.DataFrame(rows["FULL"]).to_csv("results/final_full.csv", index=False)
    pd.DataFrame(rows["OOS"]).to_csv("results/final_oos.csv", index=False)
    yr.to_csv("results/final_calendar_years.csv")
