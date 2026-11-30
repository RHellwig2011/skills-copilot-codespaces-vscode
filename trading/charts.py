"""Render the report charts (results/*.png) from saved return series."""
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

GRAY, C1, C2, C3 = "#8a8a8a", "#257de0", "#f47230", "#00b894"
INK, INK2 = "#1f1f1f", "#5c5c5c"
plt.rcParams.update({"font.size": 10, "axes.edgecolor": "#cfcfcf",
                     "axes.labelcolor": INK2, "xtick.color": INK2,
                     "ytick.color": INK2, "axes.spines.top": False,
                     "axes.spines.right": False})


def panel(series, colors, title, fname, freq="D"):
    fig, (a, b) = plt.subplots(2, 1, figsize=(10, 7.2), sharex=True,
                               gridspec_kw={"height_ratios": [3, 1.6]})
    for (name, r), c in zip(series.items(), colors):
        eq = (1 + r.dropna()).cumprod()
        dd = eq / eq.cummax() - 1
        a.plot(eq.index, eq, color=c, lw=2, label=name)
        b.plot(dd.index, dd, color=c, lw=1.5)
        a.annotate(f"${eq.iloc[-1]:,.1f}", (eq.index[-1], eq.iloc[-1]),
                   xytext=(4, 0), textcoords="offset points", va="center",
                   color=INK, fontsize=9)
    a.set_yscale("log")
    from matplotlib.ticker import FuncFormatter, NullFormatter
    a.yaxis.set_major_formatter(FuncFormatter(lambda x, _: f"${x:,.0f}" if x >= 1 else f"${x:.1f}"))
    a.yaxis.set_minor_formatter(NullFormatter())
    a.set_ylabel("Growth of $1 (log)")
    a.grid(axis="y", color="#ececec", lw=0.8)
    a.legend(frameon=False, loc="upper left")
    a.set_title(title, loc="left", color=INK, fontsize=12, fontweight="bold")
    b.set_ylabel("Drawdown")
    b.yaxis.set_major_formatter(lambda x, _: f"{x:.0%}")
    b.grid(axis="y", color="#ececec", lw=0.8)
    fig.tight_layout()
    fig.savefig(fname, dpi=150)
    print("wrote", fname)


if __name__ == "__main__":
    R = pd.read_csv("results/final_daily_returns.csv", index_col=0, parse_dates=True)
    panel({k: R[k] for k in ["SPY buy&hold", "Sector Mom + Trend",
                             "SPY Trend + VolTgt", "Core Blend (1/3 each)"]},
          [GRAY, C1, C2, C3],
          "ETF backtest, Apr 2007 – Nov 2026 (5 bps/side, 1-day execution lag)",
          "results/etf_final.png")
    M = pd.read_csv("results/french_industry_monthly.csv", index_col=0, parse_dates=True)
    D = pd.read_csv("results/french_market_daily.csv", index_col=0, parse_dates=True)
    mkt = (1 + D["Market buy&hold"]).resample("ME").prod() - 1
    tvt = (1 + D["Trend 200d + vol-tgt 12%"]).resample("ME").prod() - 1
    panel({"US market buy&hold": mkt["1927":],
           "Industry momentum top3 + trend": M["Ind. momentum top3 + mkt trend"]["1927":],
           "Market trend + vol-target 12%": tvt["1927":]},
          [GRAY, C1, C2],
          "Century check on Ken French data, 1927 – Sep 2026 (10 bps/side)",
          "results/century.png")
