"""Century-long robustness checks on Ken French data (survivorship-free).

1. US market (daily, 1926+): buy&hold vs SMA trend filter vs vol targeting
   vs both combined.
2. 10 industry portfolios (monthly, 1926+): 12-1 industry momentum vs
   equal weight, with and without a market trend filter.
Results are split into four ~25-year eras so we can see whether an edge is
persistent or came from one lucky period.

    python3 french_research.py
"""
import numpy as np
import pandas as pd
import data, engine
import strategies as S

ERAS = [("1927-1950", "1927", "1950"), ("1951-1975", "1951", "1975"),
        ("1976-2000", "1976", "2000"), ("2001-2026", "2001", "2026"),
        ("ALL", "1927", "2026")]


def era_table(series, cash):
    rows = []
    for name, r in series.items():
        for era, a, b in ERAS:
            st = engine.stats(r[a:b], cash)
            rows.append({"strategy": name, "era": era, "CAGR": st["CAGR"],
                         "Sharpe": st["Sharpe"], "MaxDD": st["MaxDD"]})
    df = pd.DataFrame(rows)
    return df.pivot_table(index="strategy", columns="era",
                          values=["Sharpe", "CAGR", "MaxDD"], sort=False)


def market_tests():
    f = data.french_daily_factors()
    mkt = f["Mkt-RF"] + f["RF"]
    cash = f["RF"]
    px = pd.DataFrame({"MKT": (1 + mkt).cumprod()})
    ctx = S.Ctx(px, cash)
    cfg = {
        "Market buy&hold": S.buy_hold(ctx, "MKT"),
        "Trend 200d (else T-bills)": S.trend_single(ctx, "MKT", 200, "CASH"),
        "Trend 10m-ish 210d": S.trend_single(ctx, "MKT", 210, "CASH"),
        "Vol-target 12% (21d)": S.vol_target(ctx, "MKT", 0.12, 21),
        "Vol-target 15% (21d)": S.vol_target(ctx, "MKT", 0.15, 21),
        "Trend 200d + vol-tgt 12%": S.trend_voltarget(ctx, "MKT", 200, 0.12, 21),
    }
    out = {}
    for k, w in cfg.items():
        out[k] = engine.run(w, ctx.rets, cash, cost_bps=10.0)["ret"]
    return out, cash


def industry_tests():
    ind = data.french_industries(10)
    rf = data.french_factors()["RF"]
    mkt = data.french_factors()["Mkt-RF"] + rf
    px = (1 + ind).cumprod()
    px["MKT"] = (1 + mkt).cumprod()
    ctx = S.Ctx(px, rf)
    # monthly data: market "200d SMA" ~ 10-month SMA
    mkt_sma = px["MKT"].rolling(10).mean()
    inds = list(ind.columns)
    out = {}
    ew = S.equal_weight(ctx, inds)
    out["EqW 10 industries"] = ew
    for top in (3,):
        out[f"Ind. momentum top{top} 12-1"] = S.rotation(
            ctx, inds, top=top, kind="12-1", abs_filter=False, safe=None)
        rot = out[f"Ind. momentum top{top} 12-1"]
        # trend-filtered: go to T-bills when market < 10m SMA
        risk_on = (px["MKT"] > mkt_sma).reindex(rot.index)
        tf = rot.copy()
        tf.loc[~risk_on.values] = 0.0
        out[f"Ind. momentum top{top} + mkt trend"] = tf
    ew_tf = ew.copy()
    risk_on = (px["MKT"] > mkt_sma).reindex(ew.index)
    ew_tf.loc[~risk_on.values] = 0.0
    out["EqW industries + mkt trend"] = ew_tf
    res = {k: engine.run(w, ctx.rets, rf, cost_bps=10.0, lag=0)["ret"]
           for k, w in out.items()}
    return res, rf


def show(tbl, title):
    print(f"\n=== {title}")
    t = tbl.copy()
    for m in ("CAGR", "MaxDD"):
        t[m] = t[m].map(lambda x: f"{x:6.1%}")
    t["Sharpe"] = t["Sharpe"].map(lambda x: f"{x:5.2f}")
    print(t.to_string())


if __name__ == "__main__":
    pd.set_option("display.width", 250)
    m, cash = market_tests()
    mt = era_table(m, cash)
    show(mt, "US market, daily 1926-2026, 10 bps/side")
    i, rf = industry_tests()
    it = era_table(i, rf)
    show(it, "10 industries, monthly 1926-2026, 10 bps/side")
    pd.concat({"market": mt, "industry": it}).to_csv("results/french_eras.csv")
    pd.DataFrame(m).to_csv("results/french_market_daily.csv")
    pd.DataFrame(i).to_csv("results/french_industry_monthly.csv")
