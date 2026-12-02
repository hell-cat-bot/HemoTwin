"""EXP-D/E: event-model reliability audit.

E. Leakage ablation: 62 v3 features vs 58 (drop 4 actual-session-end
   features) vs 58 + planned-duration proxies, on the strict-coverage exam
   label (label_cov). Train folds 0+1 fit, early stop early_stop, isotonic
   on calibration, evaluate fold 2 (patient-clustered bootstrap).

D. Temporal transport: leave-one-year-out training (58 clean features):
   for each year, train on all other years' sessions (fit + early_stop),
   evaluate on the held-out year. Reports AUROC/ECE by year. Patients
   overlap across years; this measures era/machine transport, not new-
   patient transport (stated as such).

Usage: python scripts/research/loop1_event_audit.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression
from sklearn.metrics import roc_auc_score

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "artifacts" / "research" / "loop1"
DROP4 = ["minutes_to_end", "elapsed_frac", "uf_required_Lh", "uf_gap_Lh"]
PLAN2 = ["planned_rem_min", "planned_frac"]
PARAMS = dict(objective="binary", metric="auc", learning_rate=0.02,
              num_leaves=31, min_child_samples=60, feature_fraction=0.8,
              bagging_fraction=0.9, bagging_freq=1, num_threads=8, verbose=-1)
ROUNDS = 800
T0 = time.time()


def log(m):
    print(f"[{(time.time() - T0) / 60:6.1f} min] {m}", flush=True)


def ece(y, p, bins=10):
    y = np.asarray(y); p = np.asarray(p)
    q = np.quantile(p, np.linspace(0, 1, bins + 1))
    q = np.unique(q)
    idx = np.clip(np.digitize(p, q[1:-1]), 0, len(q) - 2)
    e = 0.0
    for b in range(len(q) - 1):
        m = idx == b
        if m.any():
            e += m.mean() * abs(p[m].mean() - y[m].mean())
    return float(e)


def cluster_bootstrap_auc(y, p, pid, n_boot=500, seed=5):
    upids, inv = np.unique(pid, return_inverse=True)
    rng = np.random.default_rng(seed)
    order = np.argsort(inv)
    bounds = np.searchsorted(inv[order], np.arange(len(upids) + 1))
    groups = [order[bounds[i]:bounds[i + 1]] for i in range(len(upids))]
    vals = []
    for _ in range(n_boot):
        pick = rng.integers(0, len(groups), len(groups))
        idx = np.concatenate([groups[i] for i in pick])
        if len(np.unique(y[idx])) < 2:
            continue
        vals.append(roc_auc_score(y[idx], p[idx]))
    return float(np.quantile(vals, .025)), float(np.quantile(vals, .975))


def train_one(df, feats, tr_mask, va_mask, cal_mask, ev_mask):
    X = df[feats].to_numpy(np.float32)
    y = df["label_cov"].to_numpy(np.float64)
    ds = lgb.Dataset(X[tr_mask & np.isfinite(y)],
                     y[tr_mask & np.isfinite(y)])
    dv = lgb.Dataset(X[va_mask & np.isfinite(y)],
                     y[va_mask & np.isfinite(y)], reference=ds)
    bst = lgb.train(PARAMS, ds, ROUNDS, valid_sets=[dv],
                    callbacks=[lgb.early_stopping(60, verbose=False)])
    mcal = cal_mask & np.isfinite(y)
    raw_cal = bst.predict(X[mcal], num_iteration=bst.best_iteration)
    y_cal = y[mcal]
    iso = IsotonicRegression(out_of_bounds="clip").fit(raw_cal, y_cal)
    raw = bst.predict(X[ev_mask], num_iteration=bst.best_iteration)
    p = iso.predict(raw)
    return bst, iso, p, y[ev_mask]


def main():
    ex = pd.read_parquet("artifacts/research/zhang_exam/exam_features.parquet")
    cb = pd.read_parquet(OUT / "cuffs.parquet",
                         columns=["session_id", "t_min", "fold", "role",
                                  "planned_rem_min", "planned_frac"])
    df = ex.merge(cb, on=["session_id", "t_min"], how="left",
                  validate="one_to_one")
    meta = json.loads((ROOT / "models/event_model_v3/v3_meta.json").read_text())
    f62 = meta["features"]
    f58 = [f for f in f62 if f not in DROP4]
    f60 = f58 + PLAN2
    tr = (df.fold < 2) & (df.role == "fit")
    va = (df.fold < 2) & (df.role == "early_stop")
    cal = (df.fold < 2) & (df.role == "calibration")
    ev = df.fold == 2
    pid_ev = df.loc[ev, "pid"].to_numpy()
    ev_mask = ev.to_numpy()
    y_ev = df.loc[ev, "label_cov"].to_numpy()
    ok = np.isfinite(y_ev)
    log(f"eval fold2 rows {int(ev_mask.sum()):,} labelled {int(ok.sum()):,} "
        f"prevalence {np.nanmean(y_ev):.4f}")

    res = {}
    for name, feats in (("v3_62", f62), ("clean_58", f58),
                        ("clean_60_planned", f60)):
        bst, iso, p, y = train_one(df, feats, tr.to_numpy(), va.to_numpy(),
                                   cal.to_numpy(), ev_mask)
        m = np.isfinite(y)
        auc = float(roc_auc_score(y[m], p[m]))
        lo, hi = cluster_bootstrap_auc(y[m], p[m], pid_ev[m])
        res[name] = dict(auroc=auc, ci=[lo, hi], ece=ece(y[m], p[m]),
                         n=int(m.sum()), best_iter=int(bst.best_iteration),
                         mean_pred=float(np.nanmean(p[m])),
                         prevalence=float(np.nanmean(y[m])))
        log(f"{name}: AUROC {auc:.4f} [{lo:.4f},{hi:.4f}] "
            f"ECE {res[name]['ece']:.4f} iter {bst.best_iteration}")

    # temporal leave-one-year-out (clean 58, single seed)
    years = pd.Series(df.session_id.str.rsplit("_", n=1).str[-1]).str[:4]
    df["year"] = pd.to_numeric(years, errors="coerce")
    log(f"years: {df.year.value_counts().sort_index().to_dict()}")
    temporal = {}
    base_tr = (df.role.isin(["fit", "early_stop"])).to_numpy()
    for yr in sorted(df.year.dropna().unique()):
        m_ev = (df.year == yr).to_numpy()
        m_tr = base_tr & ~m_ev
        X = df[f58].to_numpy(np.float32)
        y = df["label_cov"].to_numpy(np.float64)
        m_tr_l = m_tr & np.isfinite(y)
        ds = lgb.Dataset(X[m_tr_l], y[m_tr_l])
        bst = lgb.train(PARAMS, ds, 400)
        m = m_ev & np.isfinite(y)
        raw = bst.predict(X[m], num_iteration=400)
        auc = float(roc_auc_score(y[m], raw))
        temporal[int(yr)] = dict(auroc=auc, n=int(m.sum()),
                                 prevalence=float(np.nanmean(y[m])),
                                 ece_raw=ece(y[m], raw))
        log(f"year {int(yr)}: AUROC {auc:.4f} n {int(m.sum()):,} "
            f"prev {temporal[int(yr)]['prevalence']:.4f}")
    out = dict(leakage=res, temporal=temporal,
               config=dict(drop4=DROP4, planned=PLAN2,
                           params=PARAMS, rounds=ROUNDS))
    with open(OUT / "event_audit.json", "w") as fh:
        json.dump(out, fh, indent=2, default=float)
    log("saved event_audit.json")


if __name__ == "__main__":
    main()
