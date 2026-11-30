"""Run every strategy variant, split in-sample / out-of-sample, pick parameters
on in-sample only, and report how the picks did out-of-sample.

    python3 research.py            # writes results/variants.csv
"""
import itertools, os, sys
import pandas as pd
import data, engine
import strategies as S

IS_END = "2015-12-31"
OOS_START = "2016-01-01"
COST = 5.0

MULTI = ["SPY", "QQQ", "IWM", "EFA", "EEM", "VNQ",
         "IEF", "TLT", "LQD", "TIP", "GLD", "DBC"]


def variants():
    """(family, label, callable(ctx)) for every variant tested."""
    v = []
    v.append(("bench", "SPY buy&hold", lambda c: S.buy_hold(c, "SPY")))
    v.append(("bench", "60/40 SPY/IEF", lambda c: S.fixed_mix(c, {"SPY": .6, "IEF": .4})))
    v.append(("bench", "EqW 9 sectors", lambda c: S.equal_weight(c, S.SECTORS)))
    v.append(("bench", "EqW multi-asset 12", lambda c: S.equal_weight(c, MULTI)))

    for n, off in itertools.product([100, 150, 200, 250], ["IEF", "CASH"]):
        v.append(("trend_spy", f"SPY>{n}d SMA else {off}",
                  lambda c, n=n, off=off: S.trend_single(c, "SPY", n, off)))
    for m in [8, 10, 12]:
        v.append(("gtaa", f"GTAA5 {m}m SMA", lambda c, m=m: S.gtaa(c, sma_months=m)))
    for L in [3, 6, 9, 12]:
        v.append(("dual_mom", f"Dual mom SPY/EFA→IEF {L}m",
                  lambda c, L=L: S.dual_momentum(c, lookback=L)))
    for top, kind, tf in itertools.product([2, 3, 4], ["12-1", "blend"], [None, "SPY"]):
        v.append(("sector_rot", f"Sectors top{top} {kind}{' +SPY trend' if tf else ''}",
                  lambda c, top=top, kind=kind, tf=tf: S.rotation(
                      c, S.SECTORS, top=top, kind=kind, abs_filter=True,
                      trend_filter=tf, safe="IEF")))
    for top, kind, wt in itertools.product([2, 3, 4, 5], ["12-1", "blend", "6"],
                                           ["equal", "invvol"]):
        v.append(("multi_rot", f"Multi-asset top{top} {kind} {wt}",
                  lambda c, top=top, kind=kind, wt=wt: S.rotation(
                      c, MULTI, top=top, kind=kind, abs_filter=True,
                      safe="IEF", weighting=wt)))
    for tv in [None, 0.08, 0.10]:
        v.append(("risk_parity", f"Risk parity 7{'' if tv is None else f' tgt{tv:.0%}'}",
                  lambda c, tv=tv: S.risk_parity(c, target_vol=tv)))
    for tv, vd in itertools.product([0.10, 0.12, 0.15], [21, 63]):
        v.append(("voltgt_spy", f"SPY vol-target {tv:.0%} ({vd}d)",
                  lambda c, tv=tv, vd=vd: S.vol_target(c, "SPY", tv, vd)))
    for e in [5, 10, 15]:
        v.append(("rsi2", f"SPY RSI2<{e} dip-buy",
                  lambda c, e=e: S.rsi2_reversion(c, entry=e)))
    return v


def main():
    px = data.load_prices()
    cash = data.cash_daily_return(px)
    ctx = S.Ctx(px, cash)
    rows, series = [], {}
    for fam, label, fn in variants():
        w = fn(ctx)
        res = engine.run(w, ctx.rets, cash, cost_bps=COST)
        r = res["ret"]
        series[label] = r
        to = res["turnover"].sum() / (len(r) / 252)
        for period, rr in [("IS", r[:IS_END]), ("OOS", r[OOS_START:]),
                           ("FULL", r)]:
            st = engine.stats(rr, cash, label)
            if st:
                st.update(family=fam, period=period, **{"TO/yr": to})
                rows.append(st)
        print(f"  done {label}", file=sys.stderr)
    df = pd.DataFrame(rows)
    os.makedirs("results", exist_ok=True)
    df.to_csv("results/variants.csv", index=False)
    pd.DataFrame(series).to_csv("results/daily_returns.csv")
    print(f"{len(series)} variants tested")


if __name__ == "__main__":
    main()
