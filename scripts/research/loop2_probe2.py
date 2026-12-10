"""Loop-2 probe 2: stale cuff rows, event study around UF cuts, and the
between-session (prescription-driven) dose-response.

Descriptive only; dev patients (outer folds 0+1) only. Writes stdout.

Usage: python scripts/research/loop2_probe2.py [--n 60000]
"""
from __future__ import annotations

import argparse
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.splits import build_manifest  # noqa: E402

STORE = ROOT / "artifacts" / "research" / "zhang_exam" / "store_v3.pkl"
T0 = time.time()


def log(m):
    print(f"[{(time.time() - T0):6.1f}s] {m}", flush=True)


def dedupe_last(t, *cols):
    """Keep the last record at each timestamp (stable)."""
    t = np.asarray(t, float)
    keep = np.ones(len(t), bool)
    keep[:-1] = t[:-1] != t[1:]
    return (t[keep],) + tuple(np.asarray(c, float)[keep] for c in cols)


def fresh_mask(es, ed):
    f = np.ones(len(es), bool)
    f[1:] = (es[1:] != es[:-1]) | (ed[1:] != ed[:-1])
    return f


def main(n: int) -> None:
    log("loading store ...")
    store = pickle.load(open(STORE, "rb"))
    pids = sorted({s.rsplit("_", 1)[0] for s in store})
    man = build_manifest(pids)
    fold = {p: r["outer_fold"] for p, r in man["patients"].items()}
    sids = sorted(s for s in store if fold[s.rsplit("_", 1)[0]] < 2)
    rng = np.random.default_rng(11)
    pick = rng.choice(len(sids), size=min(n, len(sids)), replace=False)
    log(f"dev sessions {len(sids):,}; sample {len(pick):,}")

    n_rows = n_stale = 0
    stale_chg = stale_nochg = rows_chg = rows_nochg = 0
    fresh_gap = []
    trans = []      # one row per fresh-cuff transition
    sess = []       # one row per session (between-session design)
    for j in pick:
        sid = sids[j]
        d = store[sid]
        et, es, ed = dedupe_last(d["et"], d["es"], d["ed"])
        mt, muf = dedupe_last(d["mt"], d["muf"])
        if len(et) < 4 or len(mt) < 3:
            continue
        fr = fresh_mask(es, ed)
        n_rows += len(et)
        n_stale += int((~fr).sum())
        # did UF change at this row's minute?
        chg_t = mt[1:][np.abs(np.diff(muf)) > 0.05]
        at_chg = np.isin(et, chg_t)
        rows_chg += int(at_chg[1:].sum())
        rows_nochg += int((~at_chg[1:]).sum())
        stale_chg += int((~fr[1:] & at_chg[1:]).sum())
        stale_nochg += int((~fr[1:] & ~at_chg[1:]).sum())
        ft, fs = et[fr], es[fr]
        if len(ft) < 3:
            continue
        fresh_gap.extend(np.diff(ft))
        end = float(max(et[-1], mt[-1]))

        def uf_at(t):
            i = np.searchsorted(mt, t, side="right") - 1
            return muf[np.maximum(i, 0)]

        # ---- transitions between consecutive fresh cuffs ----
        for i in range(1, len(ft) - 1):
            t0, t1 = ft[i], ft[i + 1]
            gap = t1 - t0
            if not (10.0 <= gap <= 45.0) or t0 < 15.0 or t1 > end - 5.0:
                continue
            u_prev = float(uf_at(t0 - 0.5))          # rate before this cuff
            # changes decided at the cuff: within [t0, t0+3]
            m_at = (mt >= t0) & (mt <= t0 + 3.0)
            u_at = float(muf[m_at][-1]) if m_at.any() else u_prev
            # mean rate over the interval (LOCF on the minute grid)
            grid = np.arange(np.floor(t0) + 1, np.floor(t1) + 1)
            u_mean = float(np.mean(uf_at(grid))) if len(grid) else u_prev
            m_mid = (mt > t0 + 3.0) & (mt < t1)
            mid_chg = bool(m_mid.any() and
                           np.any(np.abs(muf[m_mid] - u_at) > 0.05))
            trans.append((sid, t0, gap, fs[i], fs[i] - fs[i - 1],
                          t0 - ft[i - 1], fs[i + 1], u_prev, u_at, u_mean,
                          mid_chg))

        # ---- session-level: prescription epoch ----
        u5 = float(uf_at(5.0))
        later = mt[(mt > 5.0)][np.abs(muf[mt > 5.0] - u5) > 0.05]
        t_first_chg = float(later[0]) if len(later) else np.inf
        s0 = float(fs[0]) if ft[0] <= 3 else np.nan
        # fresh cuff nearest 60 min inside the constant epoch
        for target in (60.0, 120.0):
            k = int(np.argmin(np.abs(ft - target)))
            ok = (abs(ft[k] - target) <= 15 and ft[k] <= t_first_chg
                  and ft[k] > 20)
            sess.append((sid, target, u5, s0,
                         float(fs[k]) if ok else np.nan,
                         float(ft[k]) if ok else np.nan,
                         float(d.get("dry") or np.nan),
                         float(d.get("pre") or np.nan),
                         float(d.get("goal") or np.nan)))

    print("\n--- stale rows ---")
    print(f"rows {n_rows:,}; identical (SBP,DBP) to previous row: "
          f"{n_stale / n_rows:.3f}")
    print(f"  at a UF-change minute: {stale_chg / max(rows_chg, 1):.3f} "
          f"(n {rows_chg:,}) | elsewhere: "
          f"{stale_nochg / max(rows_nochg, 1):.3f} (n {rows_nochg:,})")
    print("fresh-cuff gap min",
          np.round(np.quantile(fresh_gap, [.05, .25, .5, .75, .95]), 1))

    T = pd.DataFrame(trans, columns=[
        "sid", "t0", "gap", "s0", "ds_prev", "gap_prev", "s1", "u_prev",
        "u_at", "u_mean", "mid_chg"])
    T["pid"] = T.sid.str.rsplit("_", n=1).str[0]
    T["dy"] = T.s1 - T.s0
    T["du_at"] = T.u_at - T.u_prev          # <0 = cut decided at the cuff
    T["du_mean"] = T.u_mean - T.u_prev
    print(f"\n--- transitions (fresh cuff -> next fresh cuff 10-45 min): "
          f"{len(T):,} ---")
    print("at-cuff change share: cut>=0.2",
          round(float((T.du_at <= -0.2).mean()), 4), "| raise>=0.2",
          round(float((T.du_at >= 0.2).mean()), 4), "| mid-interval change",
          round(float(T.mid_chg.mean()), 4))

    # raw event study by SBP stratum: cut vs no change (no mid change)
    clean = T[~T.mid_chg].copy()
    clean["grp"] = np.where(clean.du_at <= -0.2, "cut",
                            np.where(clean.du_at >= 0.2, "raise",
                                     np.where(clean.du_at.abs() < 0.05,
                                              "hold", "small")))
    clean["sbin"] = pd.cut(clean.s0, [0, 90, 100, 110, 120, 135, 150, 400])
    tab = (clean[clean.grp.isin(["cut", "hold", "raise"])]
           .groupby(["sbin", "grp"], observed=True)
           .agg(n=("dy", "size"), dy=("dy", "mean"),
                dsprev=("ds_prev", "mean"), du=("du_at", "mean"))
           .round(2))
    print(tab.to_string())

    # OLS with simple history adjustment, patient-demeaned
    X = clean[clean.grp != "small"].copy()
    X = X[np.isfinite(X.ds_prev)]
    for c in ("dy", "s0", "ds_prev", "du_at", "t0", "gap", "u_prev"):
        X[c + "_w"] = X[c] - X.groupby("pid")[c].transform("mean")
    A = np.column_stack([X.du_at_w, X.s0_w, X.ds_prev_w, X.t0_w, X.gap_w,
                         X.u_prev_w, X.s0_w ** 2])
    coef, *_ = np.linalg.lstsq(A, X.dy_w.to_numpy(), rcond=None)
    print("\nwithin-patient OLS dy ~ du_at + s0 + ds_prev + t0 + gap + "
          "u_prev + s0^2")
    print("  coef du_at (mmHg per +1 L/h at-cuff change):", round(coef[0], 3),
          "| s0", round(coef[1], 3), "| ds_prev", round(coef[2], 3),
          "| u_prev", round(coef[5], 3))

    S = pd.DataFrame(sess, columns=["sid", "target", "u5", "s_start", "s_t",
                                    "t", "dry", "pre", "goal"])
    S["pid"] = S.sid.str.rsplit("_", n=1).str[0]
    print("\n--- between-session prescription design ---")
    for target in (60.0, 120.0):
        s = S[(S.target == target) & S.s_t.notna() & S.s_start.notna()
              & (S.u5 > 0.05) & (S.u5 < 3.0)].copy()
        s["dy"] = s.s_t - s.s_start
        s = s[s.groupby("pid").pid.transform("size") >= 8]
        for c in ("dy", "u5", "s_start", "t"):
            s[c + "_w"] = s[c] - s.groupby("pid")[c].transform("mean")
        A = np.column_stack([s.u5_w, s.s_start_w, s.t_w])
        coef, *_ = np.linalg.lstsq(A, s.dy_w.to_numpy(), rcond=None)
        res = s.dy_w.to_numpy() - A @ coef
        se = np.sqrt(res.var() / (s.u5_w ** 2).sum())
        print(f"target {int(target)} min: n {len(s):,} patients "
              f"{s.pid.nunique()} | within-patient sd(u5) "
              f"{s.u5_w.std():.3f} L/h | coef u5 {coef[0]:+.2f} mmHg per "
              f"L/h (naive se {se:.2f}) | s_start {coef[1]:+.3f}")
        s["ub"] = pd.cut(s.u5_w, [-9, -0.3, -0.1, 0.1, 0.3, 9])
        print(s.groupby("ub", observed=True)
              .agg(n=("dy", "size"), dy_w=("dy_w", "mean"),
                   s_start_w=("s_start_w", "mean")).round(2).to_string())
    log("done")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=60000)
    main(ap.parse_args().n)
