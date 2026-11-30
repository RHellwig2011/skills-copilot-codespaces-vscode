"""Full 2-step evaluation: Phase 1 then Phase 2 back-to-back, from every start
date. Leverage per phase is the in-sample pick from prop.py (re-derived here).

    python3 prop_combined.py
"""
import numpy as np
import pandas as pd
import prop

P1, P2 = list(prop.RULES)[:2]


def pick_lev(st, rule, starts):
    best = max(prop.LEVS, key=lambda L: prop.summarize(
        prop.simulate(st, L, prop.RULES[rule], starts))["pass"])
    return best


def combined(st, l1, l2, starts):
    r1 = prop.RULES[P1]; r2 = prop.RULES[P2]
    C, Lo = st["close"].values, st["low"].values
    si = st.index.get_indexer(starts).astype(np.int64)
    o1, n1 = prop._sim_core(C * l1, Lo * l1, si, r1["target"], r1["max_loss"], False,
                            r1["daily"], r1["min_days"], 0.0, 252)
    ok = (o1 == 1) & (si + n1 < len(C) - 1)
    s2 = (si + n1)[ok]
    o2, n2 = prop._sim_core(C * l2, Lo * l2, s2, r2["target"], r2["max_loss"], False,
                            r2["daily"], r2["min_days"], 0.0, 252)
    both = np.zeros(len(si), bool)
    both[np.where(ok)[0][o2 == 1]] = True
    days = np.full(len(si), np.nan)
    days[np.where(ok)[0][o2 == 1]] = n1[ok][o2 == 1] + n2[o2 == 1]
    return both.mean(), np.nanmedian(days) if both.any() else np.nan


if __name__ == "__main__":
    data = prop.load_ohlc()
    rows = []
    keep = ["Buy & hold", "Overnight hold C→O", "Trend 200d hold",
            "Trend 200d + vol-target", "Trend 200d hold, flat weekends",
            "Trend 200d + vol-target, flat weekends", "IBS<0.2 swing",
            "Zero-edge baseline (B&H minus drift)"]
    for tk in ("SPY", "QQQ"):
        sw = prop.swing_variants(data[tk])
        for k in keep:
            st = sw[k].dropna()
            st = st[st.index >= st.index[0] + pd.Timedelta(days=300)]
            starts = st.index[:-60]
            is_s, oos_s = starts[starts < "2016-01-01"], starts[starts >= "2016-01-01"]
            l1, l2 = pick_lev(st, P1, is_s), pick_lev(st, P2, is_s)
            pi, di = combined(st, l1, l2, is_s)
            po, do = combined(st, l1, l2, oos_s)
            rows.append({"strategy": f"{tk} {k}", "lev P1/P2": f"{l1:g}/{l2:g}",
                         "IS both phases": f"{pi:.0%}", "OOS both phases": f"{po:.0%}",
                         "OOS median days": do})
    df = pd.DataFrame(rows)
    print(df.to_string(index=False))
    df.to_csv("results/prop_combined.csv", index=False)
