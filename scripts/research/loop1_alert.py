"""EXP-C: lead-time-aware hazard alert policy (v2 harness, fixed refractory).

Two LightGBM models on 58 causal features (v3 62 minus 4 actual-session-end
features) + 3 causal nurse-policy features:

  p_timely = P(first onset in (t+15, t+60] | at risk at t)
  p_early  = P(first onset later than t+60 | at risk at t)

Policy: fire at a cuff when  p_timely - lam*p_early >= thr  (optionally union
with a rescue rule SBP < 98.88) under a 60-min non-resetting refractory and
a prior-onset guard (no fires once a cuff has shown SBP < 90).

Governance (Kimi review 1): train = folds 0+1 role fit; early stop = role
early_stop; TUNE = role operating (one threshold selected); EVAL = role
calibration (read once); fold 2 = one-shot confirm, frozen config.

Usage: python scripts/research/loop1_alert.py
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
LEGACY = Path(r"D:/Project_files/CODE/Hackathon/HemoTwin/HemoTwin - Copy")
OUT = ROOT / "artifacts" / "research" / "loop1"
DROP4 = ["minutes_to_end", "elapsed_frac", "uf_required_Lh", "uf_gap_Lh"]
NURSE3 = ["cut_since_min", "planned_rem_min", "planned_frac"]
PARAMS = dict(objective="binary", metric="auc", learning_rate=0.05,
              num_leaves=63, min_child_samples=80, feature_fraction=0.8,
              bagging_fraction=0.9, bagging_freq=1, num_threads=8,
              verbose=-1)
ROUNDS = 600
QS = [0.70, 0.80, 0.85, 0.90, 0.93, 0.95, 0.97, 0.98, 0.99]
T0 = time.time()


def log(m):
    print(f"[{(time.time() - T0) / 60:6.1f} min] {m}", flush=True)


def load():
    ex = pd.read_parquet("artifacts/research/zhang_exam/exam_features.parquet")
    cb = pd.read_parquet(OUT / "cuffs.parquet",
                         columns=["session_id", "t_min", "fold", "role",
                                  "at_risk", "follow_min", "cut_since_min",
                                  "planned_rem_min", "planned_frac"])
    df = ex.merge(cb, on=["session_id", "t_min"], how="left",
                  validate="one_to_one")
    assert df.at_risk.notna().all()
    meta = json.loads((ROOT / "models/event_model_v3/v3_meta.json").read_text())
    feats = [f for f in meta["features"] if f not in DROP4] + NURSE3
    return df, feats


def labels(df):
    t = df.t_min.to_numpy(np.float64)
    onset = df.onset_first.to_numpy(np.float64)
    follow = df.follow_min.to_numpy(np.float64)
    lead = onset - t
    atrisk = df.at_risk.to_numpy(bool)
    timely = np.where(np.isfinite(lead),
                      ((lead > 15) & (lead <= 60)).astype(float),
                      np.where(follow > 60, 0.0, np.nan))
    early = np.where(np.isfinite(lead),
                     (lead > 60).astype(float),
                     np.where(follow > 60, 0.0, np.nan))
    return (np.where(atrisk, timely, np.nan),
            np.where(atrisk, early, np.nan))


def sweep(sessions, idx, t_all, sbp_all, pt, pe, ev, on,
          lam, thr_vec, rescue=None, guard=True, want_flags=False):
    """Exact task02 episode semantics; refractory state is per session."""
    k = len(thr_vec)
    useful = np.zeros(k, np.int64)
    timely = np.zeros(k, np.int64)
    cf = np.zeros(k, np.int64)
    indet = np.zeros(k, np.int64)
    flags = {}
    ev_d, on_d = ev.to_dict(), on.to_dict()
    for sid in sessions:
        ii = idx[sid]
        e = int(ev_d[sid])
        onset = on_d[sid]
        last = np.full(k, -1e18)
        seen = False
        s_timely = np.zeros(k, bool)
        s_useful = np.zeros(k, bool)
        for j in ii:
            t = t_all[j]
            s = sbp_all[j]
            if s < 90.0:
                if guard:
                    seen = True
                    continue
            if guard and seen:
                continue
            can = (t - last) >= 60.0
            if not can.any():
                continue
            hit = can & (pt[j] - lam * pe[j] >= thr_vec)
            if rescue is not None and s < rescue:
                hit = can
            if not hit.any():
                continue
            if e == 1 and np.isfinite(onset):
                lead = onset - t
                if 0 < lead <= 60:
                    useful[hit] += 1
                    s_useful[hit] = True
                    if lead >= 15:
                        timely[hit] += 1
                        s_timely[hit] = True
                else:
                    indet[hit] += 1
            elif e == 0:
                cf[hit] += 1
            else:
                indet[hit] += 1
            last[hit] = t
        if want_flags:
            flags[sid] = (s_timely, s_useful, e)
    return useful, timely, cf, indet, flags


def prep(sub):
    idx = sub.groupby("session_id", observed=True).indices
    ev = sub.groupby("session_id", observed=True).session_event.first()
    on = sub.groupby("session_id", observed=True).event_time_min.first()
    return dict(sessions=sub.session_id.unique(), idx=idx,
                t=sub.t_min.to_numpy(), sbp=sub.sbp.to_numpy(),
                pt=sub.p_timely.fillna(0).to_numpy(),
                pe=sub.p_early.fillna(0).to_numpy(), ev=ev, on=on)


def counts_to_row(P, sessions, u, ti, c, d, lam, thr, rescue, tag):
    nev = int((P["ev"].loc[sessions] == 1).sum())
    return dict(tag=tag, lam=lam, thr=thr, rescue=rescue,
                timely=float(ti[0] / nev), useful=float(u[0] / nev),
                burden=float((c[0] + d[0]) / len(sessions)),
                fires=int(u[0] + c[0] + d[0]), n_event=nev,
                n_sessions=len(sessions))


def bootstrap_timely_diff(flags_h, flags_r, pid_of, n_boot=1000, seed=7):
    """Patient-cluster bootstrap CI for timely_h - timely_r on event sessions."""
    sids = [s for s, v in flags_h.items() if v[2] == 1]
    th = np.array([flags_h[s][0] for s in sids])  # (n, k)
    tr = np.array([flags_r[s][0] for s in sids])
    pids = np.array([pid_of[s] for s in sids])
    upids, inv = np.unique(pids, return_inverse=True)
    rng = np.random.default_rng(seed)
    cats = [np.where(inv == i)[0] for i in range(len(upids))]
    diffs = []
    for _ in range(n_boot):
        pick = rng.integers(0, len(cats), len(cats))
        idx = np.concatenate([cats[i] for i in pick])
        diffs.append(th[idx].mean() - tr[idx].mean())
    d = np.array(diffs)
    lo, hi = np.quantile(d, [0.025, 0.975])
    return float(th.mean() - tr.mean()), float(lo), float(hi)


def main():
    df, feats = load()
    timely, early = labels(df)
    log(f"rows {len(df):,} features {len(feats)}")
    tr = ((df.fold < 2) & (df.role == "fit")).to_numpy()
    va = ((df.fold < 2) & (df.role == "early_stop")).to_numpy()
    X = df[feats].to_numpy(np.float32)

    models = {}
    for name, y in (("timely", timely), ("early", early)):
        mtr = tr & np.isfinite(y)
        mva = va & np.isfinite(y)
        log(f"{name}: train {int(mtr.sum()):,} pos {y[mtr].mean():.4f} | "
            f"valid {int(mva.sum()):,} pos {y[mva].mean():.4f}")
        ds = lgb.Dataset(X[mtr], y[mtr])
        dv = lgb.Dataset(X[mva], y[mva], reference=ds)
        bst = lgb.train(PARAMS, ds, ROUNDS, valid_sets=[dv],
                        callbacks=[lgb.early_stopping(60, verbose=False),
                                   lgb.log_evaluation(200)])
        log(f"{name}: best_iter {bst.best_iteration} "
            f"valid_auc {bst.best_score['valid_0']['auc']:.4f}")
        models[name] = bst

    atrk = df.at_risk.to_numpy(bool)
    pred = pd.DataFrame({"session_id": df.session_id, "t_min": df.t_min,
                         "p_timely": np.nan, "p_early": np.nan})
    pred.loc[atrk, "p_timely"] = models["timely"].predict(
        X[atrk], num_iteration=models["timely"].best_iteration)
    pred.loc[atrk, "p_early"] = models["early"].predict(
        X[atrk], num_iteration=models["early"].best_iteration)
    pred.to_parquet(OUT / "alert_pred.parquet")
    with open(OUT / "alert_models_meta.json", "w") as fh:
        json.dump({k: {"best_iteration": int(v.best_iteration),
                       "valid_auc": float(v.best_score["valid_0"]["auc"])}
                   for k, v in models.items()}, fh, indent=2)

    cs = pd.read_parquet(
        LEGACY / "artifacts/review_20261108/cuff_scores.parquet",
        columns=["fold", "policy", "session_id", "t_cuff", "sbp",
                 "session_event", "event_time_min"])
    cs = cs[cs.policy == "full"].drop(columns=["policy"]).rename(
        columns={"t_cuff": "t_min"})
    cs = cs.merge(pred, on=["session_id", "t_min"], how="left",
                  validate="one_to_one").sort_values(["session_id", "t_min"])
    log(f"universe {len(cs):,}; pred missing {cs.p_timely.isna().mean():.4f}")
    cs.to_parquet(OUT / "alert_universe.parquet")

    roles = df[["session_id", "role"]].drop_duplicates()
    dev = cs[cs.fold < 2].merge(roles, on="session_id", how="left")
    tune = dev[dev.role == "operating"].copy()
    evalm = dev[dev.role == "calibration"].copy()
    log(f"TUNE sessions {tune.session_id.nunique():,} | "
        f"EVAL sessions {evalm.session_id.nunique():,}")

    PT, PE = prep(tune), prep(evalm)
    lams = [0.0, 0.25, 0.5, 1.0, 2.0, 4.0]
    rows = []
    for lam in lams:
        score = PT["pt"] - lam * PT["pe"]
        thr_vec = np.unique(np.quantile(score, QS))
        u, ti, c, d, _ = sweep(PT["sessions"], PT["idx"], PT["t"], PT["sbp"],
                               PT["pt"], PT["pe"], PT["ev"], PT["on"],
                               lam, thr_vec)
        nev = int((PT["ev"].loc[PT["sessions"]] == 1).sum())
        for thr, uu, tt, cc, dd in zip(thr_vec, u, ti, c, d):
            rows.append(dict(lam=lam, thr=float(thr), timely=tt / nev,
                             useful=uu / nev,
                             burden=(cc + dd) / len(PT["sessions"]),
                             fires=int(uu + cc + dd)))
    grid = pd.DataFrame(rows).sort_values("timely", ascending=False)
    grid.to_parquet(OUT / "alert_grid_tune.parquet")
    ok = grid[grid.burden <= 0.20]
    log("TUNE frontier (burden<=0.20, top 12 by timely):")
    print(ok.head(12).to_string(index=False))
    if len(ok) == 0:
        log("no policy under burden 0.20 on TUNE; showing least-burden rows")
        print(grid.sort_values("burden").head(8).to_string(index=False))
        best = grid.sort_values("burden").iloc[0]
    else:
        best = ok.iloc[0]

    # union with rescue at the selected lam/thr (rescue may add timely fires)
    u, ti, c, d, _ = sweep(PT["sessions"], PT["idx"], PT["t"], PT["sbp"],
                           PT["pt"], PT["pe"], PT["ev"], PT["on"],
                           float(best.lam), np.array([float(best.thr)]),
                           rescue=98.88)
    un = counts_to_row(PT, PT["sessions"], u, ti, c, d, float(best.lam),
                       float(best.thr), 98.88, "tune_union")
    log(f"TUNE union: {un}")
    cfg = dict(lam=float(best.lam), thr=float(best.thr), rescue=None,
               tune_timely=float(best.timely), tune_burden=float(best.burden))
    if un["burden"] <= 0.20 and un["timely"] > best.timely:
        cfg.update(rescue=98.88, tune_timely=un["timely"],
                   tune_burden=un["burden"])

    # ---- EVAL (one read) ----
    u, ti, c, d, fl_h = sweep(PE["sessions"], PE["idx"], PE["t"], PE["sbp"],
                              PE["pt"], PE["pe"], PE["ev"], PE["on"],
                              cfg["lam"], np.array([cfg["thr"]]),
                              rescue=cfg["rescue"], want_flags=True)
    ev_row = counts_to_row(PE, PE["sessions"], u, ti, c, d, cfg["lam"],
                           cfg["thr"], cfg["rescue"], "eval_hazard")
    log(f"EVAL selected policy: {ev_row}")
    # matched-burden rescue comparator: rescue thresholds swept on TUNE
    rows = []
    for sr in np.arange(94.0, 102.0, 0.5):
        u2, ti2, c2, d2, _ = sweep(PT["sessions"], PT["idx"], PT["t"],
                                   PT["sbp"], PT["pt"], PT["pe"], PT["ev"],
                                   PT["on"], 0.0, np.array([1.0]), rescue=sr)
        nev = int((PT["ev"].loc[PT["sessions"]] == 1).sum())
        rows.append(dict(rescue=sr, timely=float(ti2[0] / nev),
                         burden=float((c2[0] + d2[0]) / len(PT["sessions"]))))
    rgrid = pd.DataFrame(rows)
    rsel = rgrid.iloc[(rgrid.burden - ev_row["burden"]).abs().argmin()]
    u3, ti3, c3, d3, fl_r = sweep(PE["sessions"], PE["idx"], PE["t"],
                                  PE["sbp"], PE["pt"], PE["pe"], PE["ev"],
                                  PE["on"], 0.0, np.array([1.0]),
                                  rescue=float(rsel.rescue), want_flags=True)
    ev_res = counts_to_row(PE, PE["sessions"], u3, ti3, c3, d3, 0.0, 1.0,
                           float(rsel.rescue), "eval_rescue_matched")
    log(f"EVAL matched-burden rescue (SBP<{rsel.rescue}): {ev_res}")
    pid_of = dict(zip(cs.session_id, cs.session_id.str.rsplit("_", n=1)
                      .str[0]))
    dm, lo, hi = bootstrap_timely_diff(fl_h, fl_r, pid_of)
    log(f"EVAL timely diff (hazard - rescue) = {dm:+.4f} "
        f"[{lo:+.4f}, {hi:+.4f}] (patient-cluster bootstrap)")
    out = dict(cfg=cfg, tune_best=dict(best), eval_hazard=ev_row,
               eval_rescue_matched=ev_res,
               timely_diff=dict(diff=dm, lo=lo, hi=hi),
               rescue_grid=rgrid.to_dict(orient="records"))
    with open(OUT / "alert_dev_results.json", "w") as fh:
        json.dump(out, fh, indent=2)

    # ---- fold-2 one-shot confirm ----
    f2 = cs[cs.fold == 2]
    P2 = prep(f2)
    u4, ti4, c4, d4, fl2 = sweep(P2["sessions"], P2["idx"], P2["t"],
                                 P2["sbp"], P2["pt"], P2["pe"], P2["ev"],
                                 P2["on"], cfg["lam"], np.array([cfg["thr"]]),
                                 rescue=cfg["rescue"], want_flags=True)
    conf = counts_to_row(P2, P2["sessions"], u4, ti4, c4, d4, cfg["lam"],
                         cfg["thr"], cfg["rescue"], "fold2_hazard")
    log(f"FOLD-2 CONFIRM: {conf}")
    u5, ti5, c5, d5, _ = sweep(P2["sessions"], P2["idx"], P2["t"], P2["sbp"],
                               P2["pt"], P2["pe"], P2["ev"], P2["on"],
                               0.0, np.array([1.0]), rescue=98.88)
    conf_res = counts_to_row(P2, P2["sessions"], u5, ti5, c5, d5, 0.0, 1.0,
                             98.88, "fold2_rescue98.88")
    u6, ti6, c6, d6, _ = sweep(P2["sessions"], P2["idx"], P2["t"], P2["sbp"],
                               P2["pt"], P2["pe"], P2["ev"], P2["on"],
                               cfg["lam"], np.array([cfg["thr"]]),
                               rescue=cfg["rescue"], guard=False)
    conf_ng = counts_to_row(P2, P2["sessions"], u6, ti6, c6, d6, cfg["lam"],
                            cfg["thr"], cfg["rescue"], "fold2_noguard")
    log(f"fold-2 rescue-98.88 comparator: {conf_res}")
    log(f"fold-2 ablation no-guard: {conf_ng}")
    out2 = dict(confirm=conf, rescue_comparator=conf_res, no_guard=conf_ng,
                cfg=cfg)
    with open(OUT / "alert_confirm_fold2.json", "w") as fh:
        json.dump(out2, fh, indent=2)


if __name__ == "__main__":
    main()
