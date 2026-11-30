"""Print what each final strategy holds as of the latest close in the cache.
Run `python3 -c "import data; data.load_prices(refresh=True)"` first for fresh data."""
import pandas as pd
import data
import strategies as S

px = data.load_prices()
cash = data.cash_daily_return(px)
ctx = S.Ctx(px, cash)
last = px.index[-1]
# treat the latest close as a signal date (month-end rule applied today)
ctx.me = ctx.me.append(pd.DatetimeIndex([last])).unique()
ctx.pm = ctx.px.loc[ctx.me]
spy, sma = px["SPY"], px["SPY"].rolling(200).mean()
print(f"As of {last.date()}: SPY {spy[last]:.2f} vs 200d SMA {sma[last]:.2f} "
      f"-> {'RISK-ON' if spy[last] > sma[last] else 'RISK-OFF'}")
for name, w in {
    "Sector Mom + Trend": S.rotation(ctx, S.SECTORS, top=3, kind="12-1",
                                     abs_filter=False, trend_filter="SPY", safe=None),
    "SPY Trend + VolTgt": S.trend_voltarget(ctx, "SPY", 200, 0.12, 21),
    "GTAA-5": S.gtaa(ctx, sma_months=10),
}.items():
    row = w.iloc[-1]
    row = row[row > 0.001]
    held = ", ".join(f"{k} {v:.0%}" for k, v in row.items())
    rest = 1 - row.sum()
    print(f"{name:20s}: {held}{f', T-bills {rest:.0%}' if rest > 0.005 else ''}")
