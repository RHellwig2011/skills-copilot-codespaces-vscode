"""Small, explicit backtest engine.

Conventions (chosen to be conservative, i.e. to avoid look-ahead):
  * A strategy returns target weights indexed by *signal date* t. Signals may
    only use prices up to and including the close of t.
  * Orders fill at the close of the NEXT trading day (t+1); the new weights
    therefore earn returns from t+2 onward. (One full day of execution lag.)
  * Between rebalances weights drift with prices (no free daily rebalancing).
  * Cost = cost_bps * one-way turnover (sum |w_new - w_drifted|), charged on
    the fill day. Default 5 bps/side, roughly spread+slippage on liquid ETFs.
  * "CASH" earns the 13-week T-bill rate. Weights summing above 1 are financed
    at the T-bill rate (only used where explicitly labelled as levered).
"""
import numpy as np
import pandas as pd


def month_ends(index):
    """Last trading day of each month present in `index`."""
    s = pd.Series(index, index=index)
    return pd.DatetimeIndex(s.groupby([index.year, index.month]).last().values)


def run(weights, rets, cash, cost_bps=5.0, start=None, lag=1):
    """Simulate a weight schedule.

    weights : DataFrame (signal_date x assets [+ 'CASH']), rows sum to ~1.
    rets    : DataFrame of daily simple returns for the assets.
    cash    : Series of daily cash returns.
    lag     : fill `lag` bars after the signal (1 = next day's close; use 0
              only for monthly data, where the fill is the signal month's
              close and the position earns from the following month).
    Returns a DataFrame with daily 'ret', 'turnover', 'cost'.
    """
    weights = weights.fillna(0.0)
    assets = [c for c in weights.columns if c != "CASH"]
    R = rets.reindex(columns=assets).fillna(0.0)
    days = R.index
    # map each signal date to its fill day (t+1)
    pos = days.get_indexer(weights.index)
    fill = {}
    for d, p in zip(weights.index, pos):
        if p >= 0 and p + lag < len(days):
            fill[days[p + lag]] = weights.loc[d, assets].values.astype(float)
    if not fill:
        raise ValueError("no fills")
    first = min(fill)
    if start is not None:
        first = max(first, pd.Timestamp(start))
    idx = days[days >= first]

    Rv = R.loc[idx].values
    cv = cash.reindex(idx).fillna(0.0).values
    w = np.zeros(len(assets))
    out_r = np.zeros(len(idx))
    out_t = np.zeros(len(idx))
    out_c = np.zeros(len(idx))
    c = cost_bps / 1e4
    for i, d in enumerate(idx):
        # 1) earn today's return on weights held coming into today
        cash_w = 1.0 - w.sum()
        r = float(w @ Rv[i] + cash_w * cv[i])
        # drift
        gross = 1.0 + r
        if gross > 0:
            w = w * (1.0 + Rv[i]) / gross
        # 2) trade at today's close if a fill is scheduled
        if d in fill:
            tgt = fill[d]
            to = float(np.abs(tgt - w).sum())
            out_t[i] = to
            out_c[i] = to * c
            r -= to * c
            w = tgt.copy()
        out_r[i] = r
    return pd.DataFrame({"ret": out_r, "turnover": out_t, "cost": out_c},
                        index=idx)


def stats(r, cash, label=None):
    """Performance summary for a daily return series."""
    r = r.dropna()
    if len(r) < 24:
        return {}
    ppy = 12 if pd.Series(r.index).diff().median().days > 20 else 252
    cf = cash.reindex(r.index).fillna(0.0)
    yrs = len(r) / ppy
    eq = (1 + r).cumprod()
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    vol = r.std() * np.sqrt(ppy)
    ex = r - cf
    sharpe = ex.mean() / r.std() * np.sqrt(ppy) if r.std() > 0 else np.nan
    dn = ex[ex < 0]
    sortino = ex.mean() * ppy / (np.sqrt((dn ** 2).sum() / len(ex)) * np.sqrt(ppy))
    dd = eq / eq.cummax() - 1
    mdd = dd.min()
    yearly = (1 + r).groupby(r.index.year).prod() - 1
    return {
        "label": label,
        "start": r.index[0].date(), "end": r.index[-1].date(),
        "years": round(yrs, 1),
        "CAGR": cagr, "Vol": vol, "Sharpe": sharpe, "Sortino": sortino,
        "MaxDD": mdd, "Calmar": cagr / abs(mdd) if mdd < 0 else np.nan,
        "WorstYear": yearly.min(), "Final$1": eq.iloc[-1],
    }


def fmt_table(rows, cols=("CAGR", "Vol", "Sharpe", "MaxDD", "Calmar",
                          "WorstYear", "TO/yr")):
    df = pd.DataFrame(rows).set_index("label")
    show = df[[c for c in cols if c in df.columns]].copy()
    for c in ("CAGR", "Vol", "MaxDD", "WorstYear"):
        if c in show:
            show[c] = show[c].map(lambda x: f"{x:6.1%}")
    for c in ("Sharpe", "Calmar", "TO/yr"):
        if c in show:
            show[c] = show[c].map(lambda x: f"{x:5.2f}")
    return show
