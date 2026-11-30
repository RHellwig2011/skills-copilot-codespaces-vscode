"""Prop-firm challenge research.

Each strategy is reduced to a daily stream, per 1x notional exposure:
    close : P&L at the day's close (fraction of notional)
    low   : worst mark during the day (<= close), for intraday breach checks
    trade : 1 if a round trip was paid that day (cost is already deducted)
The simulator scales that by leverage (notional / initial balance), replays a
challenge starting on EVERY trading day in history, and records pass / fail /
timeout.  Leverage is chosen on in-sample start dates (1994-2015) and judged on
out-of-sample start dates (2016+).

Rule sets are parameters. They approximate two common formats; check your
firm's current rules before relying on them.

    python3 prop.py
"""
import numpy as np
import pandas as pd

COST_RT = 2.0e-4   # 2 bps round trip: micro futures commission + 1 tick, or CFD spread

RULES = {
    # 2-step CFD/forex style (FTMO-like). Overnight holds allowed.
    "2-step P1 (+10% / -10% / -5% daily)": dict(
        target=0.10, max_loss=0.10, trailing=False, daily=0.05, min_days=4,
        consistency=None, overnight=True),
    "2-step P2 (+5% / -10% / -5% daily)": dict(
        target=0.05, max_loss=0.10, trailing=False, daily=0.05, min_days=4,
        consistency=None, overnight=True),
    # Futures combine style (Topstep-like $50k): +$3k target, $2k end-of-day
    # trailing max loss that stops trailing at the start balance, $1k daily
    # loss, best day <= 50% of profit, flat every night.
    "Futures 50k (+6% / 4% EOD trailing / 2% daily)": dict(
        target=0.06, max_loss=0.04, trailing=True, daily=0.02, min_days=2,
        consistency=0.5, overnight=False),
}


# ----------------------------------------------------------------- data
def load_ohlc():
    d = pd.read_csv("data/ohlc.csv", index_col=0, parse_dates=True)
    today = pd.Timestamp.now(tz="America/New_York")
    if d.index[-1].date() == today.date() and today.hour < 17:
        d = d.iloc[:-1]                      # drop today's partial bar
    out = {}
    for t in ("SPY", "QQQ"):
        o = d[[f"{t}_{f}" for f in ("Open", "High", "Low", "Close")]].dropna()
        o.columns = ["O", "H", "L", "C"]
        out[t] = o
    return out


def _atr_pct(o, n=14):
    pc = o.C.shift(1)
    tr = pd.concat([o.H - o.L, (o.H - pc).abs(), (o.L - pc).abs()], axis=1).max(axis=1)
    return (tr / o.C).rolling(n).mean()


def _stream(close, low, trade):
    s = pd.DataFrame({"close": close, "low": np.minimum(low, close),
                      "trade": trade}).fillna(0.0)
    s["close"] -= s.trade * COST_RT
    s["low"] -= s.trade * COST_RT
    return s


# ------------------------------------------------- intraday (flat at close)
def day_trade(o, signal, stop_atr=None):
    """Buy the open on days where `signal` (known before the open) is True,
    sell the close. Optional protective stop at stop_atr x ATR% below entry."""
    sig = signal.reindex(o.index).fillna(False).astype(bool)
    oc = o.C / o.O - 1
    ol = o.L / o.O - 1
    if stop_atr is not None:
        stop = -stop_atr * _atr_pct(o).shift(1)
        hit = ol <= stop
        oc = oc.where(~hit, stop - 0.0001)   # 1 bp extra slippage on stops
        ol = ol.where(~hit, stop - 0.0001)
    t = sig.astype(float)
    return _stream(oc * t, ol * t, t)


def intraday_variants(o):
    pc = o.C.shift(1)
    ibs = ((o.C - o.L) / (o.H - o.L)).shift(1)       # yesterday's IBS
    gap = o.O / pc - 1                                # known at today's open
    atr = _atr_pct(o).shift(1)
    sma200 = o.C.rolling(200).mean().shift(1)
    up = pc > sma200
    v = {
        "Long every day O→C": pd.Series(True, index=o.index),
        "Yesterday IBS<0.25 → O→C": ibs < 0.25,
        "Gap down >0.3 ATR → O→C": gap < -0.3 * atr,
        "Gap down >0.3 ATR + uptrend": (gap < -0.3 * atr) & up,
        "IBS<0.25 + uptrend": (ibs < 0.25) & up,
    }
    out = {}
    for k, s in v.items():
        out[k] = day_trade(o, s)
        out[k + " (1 ATR stop)"] = day_trade(o, s, stop_atr=1.0)
    return out


# ------------------------------------------------ swing (overnight allowed)
def hold_stream(o, pos):
    """pos[t] = exposure held from close t-1 to close t (decided by close t-1).
    Entries/exits at the close."""
    pos = pos.reindex(o.index).fillna(0.0)
    cc = o.C / o.C.shift(1) - 1
    cl = o.L / o.C.shift(1) - 1
    trade = (pos.diff().abs() > 0).astype(float) * 0.5   # half RT per side
    return _stream(pos * cc, pos * cl, trade)


def swing_variants(o):
    c = o.C
    d = c.diff()
    up_ = d.clip(lower=0).ewm(alpha=0.5, adjust=False).mean()
    dn_ = (-d.clip(upper=0)).ewm(alpha=0.5, adjust=False).mean()
    rsi2 = 100 - 100 / (1 + up_ / dn_)
    sma200, sma5 = c.rolling(200).mean(), c.rolling(5).mean()
    ibs = (o.C - o.L) / (o.H - o.L)
    out = {}
    # RSI(2) dip-buy, exit on close > 5-day SMA
    held, p = False, []
    for t in c.index:
        if not held and c[t] > sma200[t] and rsi2[t] < 10:
            held = True
        elif held and c[t] > sma5[t]:
            held = False
        p.append(1.0 if held else 0.0)
    out["RSI2<10 dip-buy (swing)"] = hold_stream(o, pd.Series(p, c.index).shift(1))
    # IBS: buy close when IBS<0.2, exit at first close with IBS>0.8 or after 5d
    held, n, p = False, 0, []
    for t in c.index:
        if not held and ibs[t] < 0.2:
            held, n = True, 0
        elif held:
            n += 1
            if ibs[t] > 0.8 or n >= 5:
                held = False
        p.append(1.0 if held else 0.0)
    out["IBS<0.2 swing"] = hold_stream(o, pd.Series(p, c.index).shift(1))
    # overnight drift: buy close, sell next open
    on = o.O / o.C.shift(1) - 1
    out["Overnight hold C→O"] = _stream(on, np.minimum(on, 0), pd.Series(1.0, o.index))
    out["Buy & hold"] = hold_stream(o, pd.Series(1.0, o.index))
    # trend filter (from the long-run research): long while close > 200d SMA
    trend = (c > sma200).astype(float)
    out["Trend 200d hold"] = hold_stream(o, trend.shift(1))
    vol = c.pct_change().rolling(21).std() * np.sqrt(252)
    tv = (trend * (0.15 / vol).clip(upper=1.0))
    out["Trend 200d + vol-target"] = hold_stream(o, tv.shift(1))
    out["Trend 200d hold, flat weekends"] = no_weekend(o, trend.shift(1))
    out["Trend 200d + vol-target, flat weekends"] = no_weekend(o, tv.shift(1))
    # luck baseline: buy & hold with the drift removed (zero expected return)
    bh = out["Buy & hold"].copy()
    m = bh["close"].mean()
    bh["close"] -= m
    bh["low"] -= m
    out["Zero-edge baseline (B&H minus drift)"] = bh
    return out


def no_weekend(o, pos):
    """Like hold_stream but flat from Friday close to Monday open (re-enter at
    the first open after any gap of more than one calendar day)."""
    pos = pos.reindex(o.index).fillna(0.0)
    gap = pd.Series(o.index, index=o.index).diff().dt.days > 1
    cc = (o.C / o.C.shift(1) - 1).where(~gap, o.C / o.O - 1)
    cl = (o.L / o.C.shift(1) - 1).where(~gap, o.L / o.O - 1)
    trade = (pos.diff().abs() > 0).astype(float) * 0.5 + gap * (pos > 0) * 1.0
    return _stream(pos * cc, pos * cl, trade)


# -------------------------------------------------------------- simulator
from numba import njit


@njit(cache=True)
def _sim_core(C, L, starts, tgt, ml, trailing, dl, min_days, cons, max_days):
    n_s = len(starts)
    outc = np.zeros(n_s, np.int64)      # 1 pass, -1 fail, 0 timeout
    ndays = np.zeros(n_s, np.int64)
    for k in range(n_s):
        i0 = starts[k]
        eq, hwm, best, days, n = 1.0, 1.0, 0.0, 0, 0
        o = 0
        for i in range(i0, min(i0 + max_days, len(C))):
            n += 1
            floor = min(hwm - ml, 1.0) if trailing else 1.0 - ml
            worst = eq + L[i]
            if worst <= floor or worst <= eq - dl:
                o = -1
                break
            eq += C[i]
            if C[i] != 0.0:
                days += 1
            if C[i] > best:
                best = C[i]
            if trailing and eq > hwm:
                hwm = eq
            prof = eq - 1.0
            if prof >= tgt and days >= min_days:
                if cons <= 0.0 or best <= cons * prof:
                    o = 1
                    break
        outc[k] = o
        ndays[k] = n
    return outc, ndays


def simulate(stream, lev, rule, starts, max_days=252):
    """Replay one challenge per start date. Returns DataFrame of outcomes."""
    C = stream["close"].values * lev
    L = stream["low"].values * lev
    si = stream.index.get_indexer(starts).astype(np.int64)
    o, n = _sim_core(C, L, si, rule["target"], rule["max_loss"],
                     rule["trailing"], rule["daily"], rule["min_days"],
                     rule["consistency"] or 0.0, max_days)
    lab = np.where(o == 1, "pass", np.where(o == -1, "fail", "timeout"))
    return pd.DataFrame({"start": starts, "outcome": lab, "days": n})


def summarize(sim):
    vc = sim.outcome.value_counts(normalize=True)
    p = sim[sim.outcome == "pass"].days
    return {"pass": vc.get("pass", 0.0), "fail": vc.get("fail", 0.0),
            "timeout": vc.get("timeout", 0.0),
            "med_days": float(p.median()) if len(p) else np.nan}


LEVS = [0.5, 1, 1.5, 2, 3, 4, 5, 6, 8, 10]


def evaluate(streams, rule_name, step=1):
    rule = RULES[rule_name]
    rows = []
    for name, st in streams.items():
        st = st.dropna()
        st = st[st.index >= st.index[0] + pd.Timedelta(days=300)]  # warm-up
        starts = st.index[:-60:step]
        is_s = starts[starts < "2016-01-01"]
        oos_s = starts[starts >= "2016-01-01"]
        best = None
        for lev in LEVS:
            r = summarize(simulate(st, lev, rule, is_s))
            if best is None or r["pass"] > best[1]["pass"]:
                best = (lev, r)
        lev, r_is = best
        r_oos = summarize(simulate(st, lev, rule, oos_s))
        rows.append({"strategy": name, "lev": lev,
                     "IS pass": r_is["pass"], "IS fail": r_is["fail"],
                     "OOS pass": r_oos["pass"], "OOS fail": r_oos["fail"],
                     "OOS timeout": r_oos["timeout"],
                     "OOS med days": r_oos["med_days"]})
    return pd.DataFrame(rows).sort_values("IS pass", ascending=False)


def pct(df):
    df = df.copy()
    for c in df.columns:
        if "pass" in c or "fail" in c or "timeout" in c:
            df[c] = df[c].map(lambda x: f"{x:5.0%}")
    return df


if __name__ == "__main__":
    import sys
    pd.set_option("display.width", 220)
    data = load_ohlc()
    allres = []
    for tk in ("SPY", "QQQ"):
        o = data[tk]
        intr = {f"{tk} {k}": v for k, v in intraday_variants(o).items()}
        sw = {f"{tk} {k}": v for k, v in swing_variants(o).items()}
        for rn, rule in RULES.items():
            streams = intr if not rule["overnight"] else {**intr, **sw}
            df = evaluate(streams, rn)
            df.insert(0, "rules", rn)
            allres.append(df)
            print(f"\n=== {tk} | {rn}", file=sys.stderr)
            print(pct(df.drop(columns="rules")).to_string(index=False), file=sys.stderr)
    pd.concat(allres).to_csv("results/prop_challenge.csv", index=False)
