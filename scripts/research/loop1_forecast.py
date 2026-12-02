"""EXP-B: policy-aware nadir forecast (cross-fitted).

The 13 future-UF "oracle" features of Forecast-v2 are post-treatment: the
nurse cuts UF in response to falling SBP, so observed future UF partly
encodes the outcome. This experiment learns the controller instead:

  Stage 1  UF-policy models: 59 causal features -> 12 future-UF summaries
           (cross-fitted by patient inside dev-fit; 2 seeds).
  Stage 2  Nadir models, identical rows/seeds:
             fair    : 59 causal features
             policy  : 59 + 12 predicted summaries (OOF in training,
                       deployment policy at eval)
             oracle  : 59 + observed future-UF summaries (diagnostic bound)

Governance: train folds 0+1 role fit; early stop role early_stop; TUNE =
operating, EVAL = calibration (one read); fold 2 one-shot confirm.
Gate: paired MAE improvement >= 0.5 mmHg vs retrained fair on EVAL with
patient-cluster bootstrap 95% upper bound < 0.

Usage: python scripts/research/loop1_forecast.py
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
SEEDS = (42, 43, 44)
UF_RAW = ["uf_future_at_h", "uf_mean_h", "uf_min_h", "uf_max_h",
          "uf_seg_1_15", "uf_seg_16_30", "uf_seg_31_45", "uf_seg_46_60",
          "uf_zero_share_h", "uf_slope_60"]
UF_ALL = UF_RAW + ["uf_cum_h", "uf_reduction_ref_h"]
PARAMS_NADIR = dict(objective="regression", metric="l2",
                    learning_rate=0.05, num_leaves=31, min_child_samples=50,
                    feature_fraction=0.9, bagging_fraction=1.0,
                    num_threads=8, verbose=-1)
PARAMS_UF = dict(objective="regression", metric="l2", learning_rate=0.06,
                 num_leaves=31, min_child_samples=40, feature_fraction=0.8,
                 bagging_fraction=0.9, bagging_freq=1, num_threads=8,
                 verbose=-1)
NADIR_ROUNDS, UF_ROUNDS = 900, 400
T0 = time.time()


def log(m):
    print(f"[{(time.time() - T0) / 60:6.1f} min] {m}", flush=True)


def pid_of(sessions):
    return pd.Series(sessions).str.rsplit("_", n=1).str[0].to_numpy()


def predict_uf(tr, targets, frames):
    """Train per-target UF models on tr; return list of prediction frames."""
    X = tr[FEATS59].to_numpy(np.float32)
    outs = [pd.DataFrame(index=f.index) for f in frames]
    for tgt in targets:
        y = tr[tgt].to_numpy(np.float64)
        m = np.isfinite(y)
        ds = lgb.Dataset(X[m], y[m])
        bst = lgb.train(PARAMS_UF, ds, UF_ROUNDS)
        for o, f in zip(outs, frames):
            o[tgt] = bst.predict(f[FEATS59].to_numpy(np.float32))
    for o, f in zip(outs, frames):
        o["uf_cum_h"] = o["uf_mean_h"]
        ref = f["uf_ref"].to_numpy()
        with np.errstate(divide="ignore", invalid="ignore"):
            o["uf_reduction_ref_h"] = 1.0 - o["uf_mean_h"] / np.where(
                np.abs(ref) > 1e-6, ref, np.nan)
    return outs


def train_uf_ensemble(tr, targets, frames, seeds=(42, 43)):
    outs = None
    for s in seeds:
        PARAMS_UF["seed"] = s
        o = predict_uf(tr, targets, frames)
        outs = o if outs is None else [a.add(b, fill_value=0) for a, b in
                                       zip(outs, o)]
    for o in outs:
        for c in o.columns:
            o[c] = o[c] / len(seeds)
    return outs


def fit_nadir(tr, va, feats):
    X = tr[feats].to_numpy(np.float32)
    y = tr["obs_nadir"].to_numpy(np.float64)
    Xv = va[feats].to_numpy(np.float32)
    yv = va["obs_nadir"].to_numpy(np.float64)
    models = []
    for s in SEEDS:
        p = dict(PARAMS_NADIR, seed=s)
        ds = lgb.Dataset(X, y)
        dv = lgb.Dataset(Xv, yv, reference=ds)
        bst = lgb.train(p, ds, NADIR_ROUNDS, valid_sets=[dv],
                        callbacks=[lgb.early_stopping(60, verbose=False)])
        models.append((bst, bst.best_iteration))
    return models


def predict(models, df, feats):
    X = df[feats].to_numpy(np.float32)
    return np.mean([m.predict(X, num_iteration=bi) for m, bi in models],
                   axis=0)


def bootstrap_delta_mae(pa, pb, y, pid, n_boot=2000, seed=11):
    ea, eb = np.abs(pa - y), np.abs(pb - y)
    upids, inv = np.unique(pid, return_inverse=True)
    rng = np.random.default_rng(seed)
    order = np.argsort(inv)
    bounds = np.searchsorted(inv[order], np.arange(len(upids) + 1))
    groups = [order[bounds[i]:bounds[i + 1]] for i in range(len(upids))]
    d = []
    for _ in range(n_boot):
        pick = rng.integers(0, len(groups), len(groups))
        idx = np.concatenate([groups[i] for i in pick])
        d.append(np.nanmean(ea[idx]) - np.nanmean(eb[idx]))
    d = np.array(d)
    return float(np.nanmean(ea) - np.nanmean(eb)), float(np.quantile(d, .025)), \
        float(np.quantile(d, .975))


def main():
    global FEATS59
    a = pd.read_parquet(OUT / "anchors.parquet")
    meta = json.loads((ROOT / "models/physiotwin_v4/train_meta.json").read_text())
    FEATS59 = meta["features"]
    # observed oracle block (already computed with the true reference UF)
    # policy inputs must be causal only: current UF rate stands in as the
    # reference for the derived reduction feature in both train and inference.
    a["uf_ref"] = a["uf_Lh"]
    tr = a[(a.fold < 2) & (a.role == "fit")].copy()
    va = a[(a.fold < 2) & (a.role == "early_stop")].copy()
    tune = a[(a.fold < 2) & (a.role == "operating")].copy()
    evalm = a[(a.fold < 2) & (a.role == "calibration")].copy()
    f2 = a[a.fold == 2].copy()
    log(f"train {len(tr)} | early {len(va)} | tune {len(tune)} | "
        f"eval {len(evalm)} | fold2 {len(f2)}")

    # ---- stage 1a: cross-fitted OOF UF predictions inside dev-fit ----
    pids = pid_of(tr.session_id.to_numpy())
    upid = np.array(sorted(set(pids)))
    rng = np.random.default_rng(3)
    perm = rng.permutation(len(upid))
    fold_of = {p: int(i % 3) for p, i in zip(upid[perm], np.arange(len(upid)))}
    inner_f = pd.Series(pids).map(fold_of).to_numpy()
    oof_parts = []
    log("cross-fitting UF policy (3 inner folds) ...")
    for f in range(3):
        m_tr = inner_f != f
        m_te = inner_f == f
        te = tr[m_te].copy()
        o = train_uf_ensemble(tr[m_tr], UF_RAW, [te])[0]
        o = o.add_suffix("_pred")
        oof_parts.append(o)
        log(f"  inner fold {f}: train {int(m_tr.sum())} -> pred {int(m_te.sum())}")
    oof = pd.concat(oof_parts).reindex(tr.index)
    tr = tr.join(oof)
    tr_ok = tr[FEATS59 + [c + "_pred" for c in UF_ALL]].copy()
    tr_ok["obs_nadir"] = tr["obs_nadir"]

    # ---- stage 1b: deployment UF policy (all dev-fit) ----
    log("refit deployment UF policy on all dev-fit ...")
    frames = [tune, evalm, f2, va]
    deps = train_uf_ensemble(tr, UF_RAW, frames)
    tune_p = tune.join(deps[0].add_suffix("_pred"))
    eval_p = evalm.join(deps[1].add_suffix("_pred"))
    f2_p = f2.join(deps[2].add_suffix("_pred"))
    va_p = va.join(deps[3].add_suffix("_pred"))

    feats_fair = FEATS59
    feats_pred = FEATS59 + [c + "_pred" for c in UF_ALL]
    feats_orc = FEATS59 + UF_ALL

    # ---- stage 2: nadir models ----
    log("fit nadir models (fair / policy / oracle) ...")
    res = {}
    preds = {}
    for name, feats, trd, vad, evals in (
            ("fair", feats_fair, tr, va, {"tune": tune, "eval": evalm,
                                          "fold2": f2}),
            ("policy", feats_pred, tr_ok, va_p, {"tune": tune_p,
                                                 "eval": eval_p,
                                                 "fold2": f2_p}),
            ("oracle", feats_orc, tr, va, {"tune": tune, "eval": evalm,
                                           "fold2": f2})):
        ms = fit_nadir(trd, vad, feats)
        res[name] = {}
        preds[name] = {}
        for tag, dd in evals.items():
            p = predict(ms, dd, feats)
            y = dd["obs_nadir"].to_numpy(np.float64)
            pid = pid_of(dd.session_id.to_numpy())
            res[name][tag] = dict(
                n=len(dd), mae=float(np.nanmean(np.abs(p - y))),
                bias=float(np.nanmean(y - p)),
                rmse=float(np.sqrt(np.nanmean((y - p) ** 2))))
            preds[name][tag] = (p, y, pid)
        log(f"{name}: " + " | ".join(
            f"{t} MAE {res[name][t]['mae']:.4f}" for t in evals))

    # ---- paired bootstrap + gate ----
    gate = {}
    for tag in ("tune", "eval", "fold2"):
        pf, y, pid = preds["fair"][tag]
        pp = preds["policy"][tag][0]
        d, lo, hi = bootstrap_delta_mae(pp, pf, y, pid)
        gate[tag] = dict(policy_minus_fair_mae=res["policy"][tag]["mae"] -
                         res["fair"][tag]["mae"],
                         paired_diff=d, lo=lo, hi=hi)
    gate_pass = (gate["eval"]["policy_minus_fair_mae"] <= -0.5 and
                 gate["eval"]["hi"] < 0)
    log("paired bootstrap deltas (policy - fair):")
    print(json.dumps(gate, indent=2))
    log(f"EXP-B EVAL gate (<= -0.5 mmHg, CI hi<0): {gate_pass}")

    # UF policy quality (vs observed summaries) on dev and fold 2
    ufq = {}
    for tag, dd in (("tune", tune_p), ("eval", eval_p), ("fold2", f2_p)):
        ufq[tag] = {c: float(np.nanmean(np.abs(dd[c] - dd[c + "_pred"])))
                    for c in UF_RAW if c in dd}
    out = dict(results=res, paired=gate, gate_eval_pass=bool(gate_pass),
               uf_policy_mae=ufq,
               provenance=dict(seeds=list(SEEDS), rounds=NADIR_ROUNDS,
                               features_fair=len(feats_fair),
                               features_policy=len(feats_pred)))
    with open(OUT / "forecast_results.json", "w") as fh:
        json.dump(out, fh, indent=2, default=float)
    # audit dumps + split-conformal reliability (calibrate on TUNE, evaluate
    # on EVAL and fold 2; patient-disjoint calibration set)
    rows = []
    for name in ("fair", "policy", "oracle"):
        for tag in ("tune", "eval", "fold2"):
            p, y, pid = preds[name][tag]
            dd = {"fair": {"tune": tune, "eval": evalm, "fold2": f2},
                  "policy": {"tune": tune_p, "eval": eval_p, "fold2": f2_p},
                  "oracle": {"tune": tune, "eval": evalm, "fold2": f2}}[name][tag]
            rows.append(pd.DataFrame(dict(variant=name, tag=tag,
                                          session_id=dd.session_id.to_numpy(),
                                          pid=pid, pred=p, y=y)))
    pd.concat(rows).to_parquet(OUT / "forecast_predictions.parquet",
                               index=False)
    conf = {}
    for name in ("fair", "policy"):
        p_t, y_t, _ = preds[name]["tune"]
        q = float(np.quantile(np.abs(y_t - p_t), 0.90))
        conf[name] = {"q90_abs": q}
        for tag in ("eval", "fold2"):
            p, y, pid = preds[name][tag]
            inside = np.abs(y - p) <= q
            crash = y < 90
            conf[name][tag] = dict(
                coverage=float(inside.mean()),
                width_mmHg=2 * q,
                coverage_crash_slice=float(inside[crash].mean())
                if crash.any() else None,
                n_crash=int(crash.sum()))
    out["conformal"] = conf
    with open(OUT / "forecast_results.json", "w") as fh:
        json.dump(out, fh, indent=2, default=float)
    log("conformal coverage: " + json.dumps(conf, default=float))


if __name__ == "__main__":
    main()
