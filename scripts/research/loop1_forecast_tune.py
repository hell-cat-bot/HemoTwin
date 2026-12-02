"""Forecast tuning (EXP-B follow-up): causal feature/hyperparameter search.

All candidates use strictly causal inputs. Selection on TUNE (operating
role), verification on EVAL (calibration role, top-2 only), then ONE fold-2
confirm of the selected configuration. The pre-registered EXP-B test
(fair / policy / oracle) is already recorded; this is a new segment.

Usage: python scripts/research/loop1_forecast_tune.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "artifacts" / "research" / "loop1"
LEGACY = Path(r"D:/Project_files/CODE/Hackathon/HemoTwin/HemoTwin - Copy")
SEEDS = (42, 43, 44)
T0 = time.time()


def log(m):
    print(f"[{(time.time() - T0) / 60:6.1f} min] {m}", flush=True)


def pid_of(s):
    return pd.Series(s).str.rsplit("_", n=1).str[0].to_numpy()


def build():
    a = pd.read_parquet(OUT / "anchors.parquet")
    meta = json.loads((ROOT / "models/physiotwin_v4/train_meta.json").read_text())
    base = meta["features"]
    hist = pd.read_parquet(
        LEGACY / "artifacts/review_20261108/hist_features_v3.parquet",
        columns=["session_id", "hist_uf_nadir_sens10", "hist_typical_drop10",
                 "idwg_kg", "idi_days", "hist_prev_uf", "hist_uf_mean3",
                 "hist_nadir_std10", "dia_temp_c", "hist_dur_mean10"])
    a = a.merge(hist, on="session_id", how="left", validate="many_to_one")
    cb = pd.read_parquet(OUT / "cuffs.parquet",
                         columns=["session_id", "t_min", "cut_since_min"])
    cb = cb.rename(columns={"t_min": "t_anchor"})
    a = a.merge(cb, on=["session_id", "t_anchor"], how="left",
                validate="one_to_one")
    a["planned_rem_min"] = a["hist_dur_mean10"] - a["t_anchor"]
    a["planned_frac"] = a["t_anchor"] / a["hist_dur_mean10"]
    a["uf_progress_gap"] = a["frac_uf_done"] - a["planned_frac"]
    a["uf_deficit_L"] = a["uf_goal_L"] - a["cum_uf_L"]
    a["proj_uf_Lh"] = 60.0 * a["uf_deficit_L"] / a["planned_rem_min"].clip(lower=5)
    a["sbp_delta_30"] = a["sbp_now"] - a["sbp_mean_30"]
    a["sbp_delta_60"] = a["sbp_now"] - a["sbp_mean_60"]
    a["map_delta_30"] = a["map_now"] - a["map_slope_30"] * 30
    return a, base


EXTRA = ["hist_uf_nadir_sens10", "hist_typical_drop10", "idwg_kg", "idi_days",
         "hist_prev_uf", "hist_uf_mean3", "hist_nadir_std10", "dia_temp_c"]
NURSE = ["cut_since_min", "planned_rem_min", "planned_frac"]
ENG = ["uf_progress_gap", "uf_deficit_L", "proj_uf_Lh", "sbp_delta_30",
       "sbp_delta_60", "map_delta_30"]
HP = dict(learning_rate=0.03, num_leaves=63, min_child_samples=30,
          feature_fraction=0.75, bagging_fraction=0.9, bagging_freq=1,
          num_threads=8, verbose=-1)
BASE_PARAMS = dict(objective="regression", metric="l2", learning_rate=0.05,
                   num_leaves=31, min_child_samples=50, feature_fraction=0.9,
                   bagging_fraction=1.0, num_threads=8, verbose=-1)


def fit_pred(tr, va, ev, feats, params, rounds, delta):
    X = tr[feats].to_numpy(np.float32)
    y = tr["obs_nadir"].to_numpy(np.float64)
    if delta:
        y = y - tr["sbp_now"].to_numpy(np.float64)
    Xv = va[feats].to_numpy(np.float32)
    yv = va["obs_nadir"].to_numpy(np.float64)
    if delta:
        yv = yv - va["sbp_now"].to_numpy(np.float64)
    preds = []
    for s in SEEDS:
        p = dict(params, seed=s)
        ds = lgb.Dataset(X, y)
        dv = lgb.Dataset(Xv, yv, reference=ds)
        bst = lgb.train(p, ds, rounds, valid_sets=[dv],
                        callbacks=[lgb.early_stopping(80, verbose=False)])
        pr = bst.predict(ev[feats].to_numpy(np.float32),
                         num_iteration=bst.best_iteration)
        if delta:
            pr = pr + ev["sbp_now"].to_numpy(np.float64)
        preds.append(pr)
    return np.mean(preds, axis=0)


def mae(y, p):
    return float(np.nanmean(np.abs(y - p)))


def main():
    a, base = build()
    tr = a[(a.fold < 2) & (a.role == "fit")].copy()
    va = a[(a.fold < 2) & (a.role == "early_stop")].copy()
    tune = a[(a.fold < 2) & (a.role == "operating")].copy()
    evalm = a[(a.fold < 2) & (a.role == "calibration")].copy()
    f2 = a[a.fold == 2].copy()
    log(f"rows train {len(tr)} early {len(va)} tune {len(tune)} eval {len(evalm)} fold2 {len(f2)}")
    configs = {
        "base59": (base, BASE_PARAMS, 900, False),
        "hist": (base + EXTRA, BASE_PARAMS, 900, False),
        "nurse": (base + NURSE, BASE_PARAMS, 900, False),
        "eng": (base + ENG, BASE_PARAMS, 900, False),
        "all": (base + EXTRA + NURSE + ENG, BASE_PARAMS, 900, False),
        "all_delta": (base + EXTRA + NURSE + ENG, BASE_PARAMS, 1200, True),
        "all_hp": (base + EXTRA + NURSE + ENG, HP, 1600, False),
        "all_hp_delta": (base + EXTRA + NURSE + ENG, HP, 1600, True),
    }
    rows = []
    preds_tune = {}
    for name, (feats, params, rounds, delta) in configs.items():
        pt = fit_pred(tr, va, tune, feats, params, rounds, delta)
        yt = tune["obs_nadir"].to_numpy(np.float64)
        rows.append(dict(cfg=name, n_feats=len(feats), tune_mae=mae(yt, pt),
                         tune_bias=float(np.nanmean(yt - pt))))
        preds_tune[name] = pt
        log(f"{name}: tune MAE {rows[-1]['tune_mae']:.4f} | "
            f"bias {rows[-1]['tune_bias']:+.3f}")
    grid = pd.DataFrame(rows).sort_values("tune_mae")
    top2 = grid.head(2).cfg.tolist()
    log(f"top-2 by TUNE: {top2} (EVAL read once for these)")
    final = []
    for name in top2:
        feats, params, rounds, delta = configs[name]
        pe = fit_pred(tr, va, evalm, feats, params, rounds, delta)
        ye = evalm["obs_nadir"].to_numpy(np.float64)
        final.append(dict(cfg=name, eval_mae=mae(ye, pe),
                          eval_bias=float(np.nanmean(ye - pe))))
        log(f"{name}: EVAL MAE {final[-1]['eval_mae']:.4f}")
    final = pd.DataFrame(final).sort_values("eval_mae")
    best = final.iloc[0].cfg
    feats, params, rounds, delta = configs[best]
    pf = fit_pred(tr, va, f2, feats, params, rounds, delta)
    yf = f2["obs_nadir"].to_numpy(np.float64)
    confirm = dict(cfg=best, fold2_mae=mae(yf, pf),
                   fold2_bias=float(np.nanmean(yf - pf)),
                   n=len(f2))
    crash = yf < 90
    confirm["recall90"] = float(np.mean(pf[crash] < 90)) if crash.any() else None
    confirm["false90"] = float(np.mean(pf[~crash] < 90))
    confirm["n_crash"] = int(crash.sum())
    curve = {}
    for cut in np.arange(88.0, 97.0, 1.0):
        curve[float(cut)] = dict(recall=float(np.mean(pf[crash] < cut)),
                                 false=float(np.mean(pf[~crash] < cut)))
    confirm["threshold_curve"] = curve
    pd.DataFrame(dict(session_id=f2.session_id, pred=pf, y=yf)).to_parquet(
        OUT / "forecast_tune_fold2_predictions.parquet", index=False)
    log(f"FOLD-2 CONFIRM ({best}): MAE {confirm['fold2_mae']:.4f} "
        f"bias {confirm['fold2_bias']:+.3f} n {len(f2)}")
    # bootstrap CI of the confirm MAE and delta vs base59 on fold 2
    feats_b, params_b, rounds_b, delta_b = configs["base59"]
    pb = fit_pred(tr, va, f2, feats_b, params_b, rounds_b, delta_b)
    pid = pid_of(f2.session_id.to_numpy())
    upids, inv = np.unique(pid, return_inverse=True)
    rng = np.random.default_rng(9)
    order = np.argsort(inv)
    bounds = np.searchsorted(inv[order], np.arange(len(upids) + 1))
    groups = [order[bounds[i]:bounds[i + 1]] for i in range(len(upids))]
    ea, eb = np.abs(yf - pf), np.abs(yf - pb)
    ds = []
    for _ in range(2000):
        pick = rng.integers(0, len(groups), len(groups))
        idx = np.concatenate([groups[i] for i in pick])
        ds.append(np.nanmean(ea[idx]) - np.nanmean(eb[idx]))
    ds = np.array(ds)
    confirm["delta_vs_base59"] = float(np.nanmean(ea) - np.nanmean(eb))
    confirm["delta_ci"] = [float(np.quantile(ds, .025)),
                           float(np.quantile(ds, .975))]
    log(f"fold2 delta vs base59: {confirm['delta_vs_base59']:+.4f} "
        f"[{confirm['delta_ci'][0]:+.4f}, {confirm['delta_ci'][1]:+.4f}]")
    out = dict(tune=grid.to_dict(orient="records"), eval=final.to_dict(orient="records"),
               confirm=confirm)
    with open(OUT / "forecast_tune.json", "w") as fh:
        json.dump(out, fh, indent=2, default=float)


if __name__ == "__main__":
    main()
