"""Strategy definitions. Each returns target weights indexed by signal date.

Every signal uses only data up to the close of its signal date; the engine
adds a further one-day execution lag.
"""
import numpy as np
import pandas as pd
from engine import month_ends

SECTORS = ["XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY"]


class Ctx:
    def __init__(self, px, cash):
        self.px = px.drop(columns=["^IRX"], errors="ignore")
        self.rets = self.px.pct_change(fill_method=None)
        self.cash = cash
        self.cash_idx = (1 + cash).cumprod()
        self.me = month_ends(self.px.index)
        self.pm = self.px.loc[self.me]

    def avail(self, tickers, d):
        """Tickers with a price on date d and >= 13 months of history."""
        px = self.px
        out = []
        for t in tickers:
            s = px[t]
            fv = s.first_valid_index()
            if fv is not None and pd.notna(s.get(d)) and (d - fv).days > 400:
                out.append(t)
        return out


def _frame(rows, dates, cols):
    w = pd.DataFrame(rows, index=dates).reindex(columns=cols).fillna(0.0)
    return w


def _all_cols(*groups):
    cols = []
    for g in groups:
        for t in g:
            if t not in cols:
                cols.append(t)
    return cols + ["CASH"]


# ---------------------------------------------------------------- benchmarks
def buy_hold(ctx, ticker="SPY"):
    dates = ctx.me[ctx.pm[ticker].notna()]
    return _frame([{ticker: 1.0}] * len(dates), dates, [ticker, "CASH"])


def fixed_mix(ctx, mix):
    ok = ctx.pm[list(mix)].notna().all(axis=1)
    dates = ctx.me[ok.values]
    return _frame([mix] * len(dates), dates, list(mix) + ["CASH"])


def equal_weight(ctx, tickers):
    rows, dates = [], []
    for d in ctx.me:
        a = ctx.avail(tickers, d)
        if len(a) == len(tickers):
            rows.append({t: 1 / len(a) for t in a})
            dates.append(d)
    return _frame(rows, dates, _all_cols(tickers))


# ------------------------------------------------------------ trend following
def trend_single(ctx, ticker="SPY", sma_days=200, off="IEF"):
    """Hold `ticker` while its close > SMA(sma_days) at month end, else `off`."""
    s = ctx.px[ticker]
    sma = s.rolling(sma_days).mean()
    rows, dates = [], []
    for d in ctx.me:
        if pd.isna(sma.get(d)):
            continue
        if off != "CASH" and pd.isna(ctx.px[off].get(d)):
            continue
        rows.append({ticker: 1.0} if s[d] > sma[d] else {off: 1.0})
        dates.append(d)
    return _frame(rows, dates, _all_cols([ticker], [] if off == "CASH" else [off]))


def gtaa(ctx, assets=("SPY", "EFA", "IEF", "VNQ", "DBC"), sma_months=10):
    """Faber-style: equal slots, each asset held only if above its N-month SMA."""
    assets = list(assets)
    pm = ctx.pm[assets]
    sma = pm.rolling(sma_months).mean()
    rows, dates = [], []
    for d in ctx.me:
        if sma.loc[d].isna().any():
            continue
        w = {a: 1 / len(assets) for a in assets if pm.at[d, a] > sma.at[d, a]}
        rows.append(w)
        dates.append(d)
    return _frame(rows, dates, _all_cols(assets))


# ----------------------------------------------------------------- momentum
def dual_momentum(ctx, risk=("SPY", "EFA"), safe="IEF", lookback=12):
    """Antonacci GEM: best of `risk` by L-month return if it beats T-bills,
    otherwise the safe asset."""
    risk = list(risk)
    pm = ctx.pm
    ci = ctx.cash_idx.reindex(ctx.me)
    rows, dates = [], []
    for i, d in enumerate(ctx.me):
        if i < lookback:
            continue
        p0 = ctx.me[i - lookback]
        r = pm.loc[d, risk] / pm.loc[p0, risk] - 1
        if r.isna().any() or pd.isna(pm.at[d, safe]):
            continue
        cash_r = ci[d] / ci[p0] - 1
        best = r.idxmax()
        rows.append({best: 1.0} if r[best] > cash_r else {safe: 1.0})
        dates.append(d)
    return _frame(rows, dates, _all_cols(risk, [safe]))


def _mom_score(pm, i, me, kind):
    """Momentum score at month index i. kind: '12-1', '12', '6', 'blend'."""
    def ret(a, b):  # return from month i-a to month i-b
        return pm.loc[me[i - b]] / pm.loc[me[i - a]] - 1
    if kind == "12-1":
        return ret(12, 1)
    if kind == "blend":  # 1/3/6/12-month average, a common robust choice
        return (ret(1, 0) + ret(3, 0) + ret(6, 0) + ret(12, 0)) / 4
    return ret(int(kind), 0)


def rotation(ctx, universe, top=3, kind="12-1", abs_filter=True,
             trend_filter=None, safe="IEF", weighting="equal", vol_days=63):
    """Cross-sectional momentum: hold the `top` assets by score.

    abs_filter   : a held asset must also have a positive score, else its slot
                   goes to `safe` (or cash if safe is None).
    trend_filter : if a ticker is given (e.g. 'SPY'), go fully to `safe` when
                   that ticker is below its 200-day SMA.
    weighting    : 'equal' or 'invvol' (inverse 63-day volatility).
    """
    universe = list(universe)
    pm = ctx.pm[universe]
    me = ctx.me
    vol = ctx.rets[universe].rolling(vol_days).std()
    if trend_filter:
        tf = ctx.px[trend_filter]
        tf_sma = tf.rolling(200).mean()
    rows, dates = [], []
    for i, d in enumerate(me):
        if i < 13:
            continue
        a = ctx.avail(universe, d)
        if len(a) < top + 1:
            continue
        if safe and pd.isna(ctx.px[safe].get(d)):
            continue
        sc = _mom_score(pm[a], i, me, kind).dropna()
        if len(sc) < top:
            continue
        w = {}
        if trend_filter and not (tf[d] > tf_sma[d]):
            w = {safe: 1.0} if safe else {}
        else:
            picks = sc.sort_values(ascending=False).index[:top]
            if weighting == "invvol":
                iv = 1 / vol.loc[d, picks]
                base = (iv / iv.sum()).to_dict()
            else:
                base = {p: 1 / top for p in picks}
            for p, wt in base.items():
                if abs_filter and sc[p] <= 0:
                    if safe:
                        w[safe] = w.get(safe, 0) + wt
                else:
                    w[p] = w.get(p, 0) + wt
        rows.append(w)
        dates.append(d)
    return _frame(rows, dates, _all_cols(universe, [safe] if safe else []))


# --------------------------------------------------------- risk-based / vol
def risk_parity(ctx, assets=("SPY", "EFA", "IEF", "TLT", "GLD", "DBC", "VNQ"),
                vol_days=63, target_vol=None, max_lev=1.0):
    """Inverse-volatility weights; optional portfolio vol target (cap max_lev)."""
    assets = list(assets)
    r = ctx.rets[assets]
    vol = r.rolling(vol_days).std() * np.sqrt(252)
    rows, dates = [], []
    for d in ctx.me:
        v = vol.loc[d]
        if v.isna().any():
            continue
        w = (1 / v) / (1 / v).sum()
        if target_vol:
            hist = r.loc[:d].iloc[-vol_days:]
            pv = float(np.sqrt(w @ hist.cov().values @ w) * np.sqrt(252))
            w = w * min(max_lev, target_vol / pv)
        rows.append(w.to_dict())
        dates.append(d)
    return _frame(rows, dates, _all_cols(assets))


def vol_target(ctx, ticker="SPY", target=0.15, vol_days=21, max_lev=1.0):
    """Scale exposure to hit a target vol, using trailing realized vol."""
    r = ctx.rets[ticker]
    v = r.rolling(vol_days).std() * np.sqrt(252)
    rows, dates = [], []
    for d in ctx.me:
        if pd.isna(v.get(d)):
            continue
        rows.append({ticker: min(max_lev, target / v[d])})
        dates.append(d)
    return _frame(rows, dates, [ticker, "CASH"])


# -------------------------------------------------- short-term mean reversion
def rsi2_reversion(ctx, ticker="SPY", entry=10, exit_sma=5, trend_sma=200):
    """Daily Connors-style RSI(2): buy oversold dips in an uptrend; exit when
    close > 5-day SMA. Signals evaluated every day at the close."""
    s = ctx.px[ticker].dropna()
    d = s.diff()
    up = d.clip(lower=0).ewm(alpha=1 / 2, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / 2, adjust=False).mean()
    rsi = 100 - 100 / (1 + up / dn)
    tsma = s.rolling(trend_sma).mean()
    xsma = s.rolling(exit_sma).mean()
    held, rows, dates = False, [], []
    for t in s.index[trend_sma:]:
        new = held
        if not held and s[t] > tsma[t] and rsi[t] < entry:
            new = True
        elif held and s[t] > xsma[t]:
            new = False
        if new != held or not dates:
            rows.append({ticker: 1.0} if new else {})
            dates.append(t)
        held = new
    return _frame(rows, dates, [ticker, "CASH"])


def trend_voltarget(ctx, ticker="SPY", sma_days=200, target=0.12, vol_days=21,
                    off="CASH", max_lev=1.0):
    """Vol-targeted exposure while above the SMA; `off` asset when below."""
    s = ctx.px[ticker]
    sma = s.rolling(sma_days).mean()
    v = ctx.rets[ticker].rolling(vol_days).std() * np.sqrt(252)
    rows, dates = [], []
    for d in ctx.me:
        if pd.isna(sma.get(d)) or pd.isna(v.get(d)):
            continue
        if off != "CASH" and pd.isna(ctx.px[off].get(d)):
            continue
        if s[d] > sma[d]:
            rows.append({ticker: min(max_lev, target / v[d])})
        else:
            rows.append({} if off == "CASH" else {off: 1.0})
        dates.append(d)
    return _frame(rows, dates, _all_cols([ticker], [] if off == "CASH" else [off]))
