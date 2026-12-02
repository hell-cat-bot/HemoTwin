"""Loop-1 data build: cuff hazard table + anchor forecast table.

Outputs (artifacts/research/loop1/):
  cuffs.parquet   1.83M scorable cuffs: fold/role, lead-time hazard labels,
                  nurse-cut features, planned-duration proxies.
  anchors.parquet 38,143 forecast anchors: 59 causal features, 13 oracle
                  future-UF features (training only), targets, fold/role.

Frozen sources (legacy workspace):
  exam_features.parquet, predictions_outer_v2.parquet, anchors_base.pkl,
  hist_features_v3.parquet, twin_state_v1.parquet, store_v3.pkl.

Usage: python scripts/research/loop1_build.py [--skip-cuffs] [--skip-anchors]
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src import actual_uf as A  # noqa: E402
from src.features import causal_anchor_features  # noqa: E402
from src.splits import build_manifest  # noqa: E402

LEGACY = Path(r"D:/Project_files/CODE/Hackathon/HemoTwin/HemoTwin - Copy")
OUT = ROOT / "artifacts" / "research" / "loop1"
OUT.mkdir(parents=True, exist_ok=True)

HIST8 = ["hist_idh_rate10", "hist_mean_nadir3", "hist_mean_nadir10",
         "hist_prev_nadir", "hist_mean_first_sbp3", "hist_early_crash10",
         "hist_last_idh", "hist_n_sessions"]
UF13 = ["horizon_min", "uf_future_at_h", "uf_cum_h", "uf_mean_h", "uf_min_h",
        "uf_max_h", "uf_seg_1_15", "uf_seg_16_30", "uf_seg_31_45",
        "uf_seg_46_60", "uf_zero_share_h", "uf_reduction_ref_h", "uf_slope_60"]
FEATS59 = [
    "sbp_now", "dbp_now", "map_now", "sbp_mean_15", "sbp_min_15",
    "sbp_slope_15", "sbp_mean_30", "sbp_min_30", "sbp_slope_30",
    "sbp_mean_60", "sbp_min_60", "sbp_slope_60", "sbp_mean_120",
    "sbp_min_120", "sbp_slope_120", "sbp_drop_from_max", "n_bp_so_far",
    "uf_Lh", "blood_flow", "conductivity", "dia_temp", "cum_uf_L", "age",
    "sex_M", "dm", "vintage_years", "dry_weight", "pre_weight", "uf_goal_L",
    "elapsed_min", "uf_ml_kg_h", "frac_uf_done", "uf_slope_15",
    "uf_slope_30", "uf_var_30", "uf_over13", "cond_dev", "temp_dev",
    "sbp_std_30", "sbp_std_60", "pulse_pressure", "map_slope_30",
    "gap_since_last", "n_bp_60", "month", "k_pat", "beta_pat",
    "twin_D_now", "twin_refill_Lh", "twin_refill_ratio", "twin_pred_nadir",
] + HIST8
BINS = [(0.0, 15.0), (15.0, 30.0), (30.0, 45.0), (45.0, 60.0)]
T0 = time.time()


def log(msg: str) -> None:
    print(f"[{(time.time() - T0) / 60:6.1f} min] {msg}", flush=True)


def session_fold_role(cuffs: pd.DataFrame) -> pd.DataFrame:
    pids = sorted(cuffs.pid.unique())
    man = build_manifest(pids)
    log(f"manifest: {len(pids)} patients, sha {man['manifest_sha256'][:16]}")
    fold = {p: r["outer_fold"] for p, r in man["patients"].items()}
    role = {p: r["inner_role"] for p, r in man["patients"].items()}
    s = (cuffs.groupby("session_id", observed=True)
         .pid.first().reset_index())
    s["fold"] = s.pid.map(fold).astype("int8")
    s["role"] = s.pid.map(role)
    return s[["session_id", "pid", "fold", "role"]]


def nurse_cut_times(store: dict) -> dict:
    """Per-session sustained UF-cut times (muf drop > 0.1 L/h, t>2, not end)."""
    out = {}
    for sid, d in store.items():
        mt = np.asarray(d.get("mt", []), dtype=float)
        muf = np.asarray(d.get("muf", []), dtype=float)
        if len(mt) < 4:
            out[sid] = np.empty(0, np.float32)
            continue
        ok = np.isfinite(mt) & np.isfinite(muf)
        mt, muf = mt[ok], muf[ok]
        cuts = mt[1:][np.diff(muf) < -0.1]
        cuts = cuts[(cuts > 2.0) & (cuts < mt[-1] - 10.0)]
        out[sid] = cuts.astype(np.float32)
    return out


def build_cuffs() -> pd.DataFrame:
    log("load exam features ...")
    df = pd.read_parquet("artifacts/research/zhang_exam/exam_features.parquet")
    log(f"cuffs {len(df):,} sessions {df.session_id.nunique():,}")
    sess = session_fold_role(df)
    df = df.merge(sess[["session_id", "fold", "role"]], on="session_id",
                  how="left", validate="many_to_one")
    assert df.fold.notna().all(), "unmapped session folds"

    # frozen fold check against cuff_scores
    log("verify folds against cuff_scores ...")
    cs = pd.read_parquet(
        LEGACY / "artifacts/review_20261108/cuff_scores.parquet",
        columns=["session_id", "fold"])
    cs = cs.drop_duplicates("session_id")
    chk = df[["session_id", "fold"]].drop_duplicates().merge(
        cs, on="session_id", how="inner", suffixes=("", "_ref"))
    bad = int((chk.fold != chk.fold_ref).sum()) if len(chk) else -1
    log(f"fold check: {len(chk):,} sessions compared, mismatches {bad}")
    assert bad == 0, "fold mapping disagrees with frozen cuff_scores"

    # hazard labels
    t = df.t_min.to_numpy(np.float64)
    onset = df.onset_first.to_numpy(np.float64)
    end = df.session_end.to_numpy(np.float64)
    lead = onset - t
    follow = end - t
    post = df.is_post_onset.to_numpy(bool) | (np.isfinite(lead) & (lead <= 0))
    for lo, hi in BINS:
        k = f"h{int(lo)}_{int(hi)}"
        y = np.where(np.isfinite(lead) & (lead > lo) & (lead <= hi), 1.0,
                     np.where(np.isfinite(lead) & (lead > hi), 0.0,
                              np.where(~np.isfinite(lead), 0.0, np.nan)))
        mask = np.where(np.isfinite(lead), lead > lo, follow > lo)
        y = np.where(mask & ~post, y, np.nan)
        df[k] = y.astype("float32")
    df["at_risk"] = ~post
    df["lead_min"] = np.where(post, np.nan, lead).astype("float32")
    df["follow_min"] = follow.astype("float32")

    # nurse cut features
    log("load store for nurse-cut features ...")
    store = pickle.load(open("artifacts/research/zhang_exam/store_v3.pkl", "rb"))
    cuts = nurse_cut_times(store)
    log("compute per-cuff cut features ...")
    g = df.groupby("session_id", observed=True, sort=False)
    cut15 = np.zeros(len(df), np.float32)
    cut30 = np.zeros(len(df), np.float32)
    since = np.full(len(df), np.nan, np.float32)
    pos = g.indices
    for sid, idx in pos.items():
        c = cuts.get(sid)
        if c is None or len(c) == 0:
            continue
        tt = t[idx]
        j = np.searchsorted(c, tt, side="right")  # cuts <= t
        last = np.where(j > 0, c[np.maximum(j - 1, 0)], np.nan)
        since[idx] = tt - last
        cut15[idx] = ((c[None, :] > tt[:, None]) &
                      (c[None, :] <= tt[:, None] + 15)).sum(1)
        cut30[idx] = ((c[None, :] > tt[:, None]) &
                      (c[None, :] <= tt[:, None] + 30)).sum(1)
    df["cut_since_min"] = since
    df["cut_next15"] = cut15.astype("float32")
    df["cut_next30"] = cut30.astype("float32")

    # planned-duration proxies (EXP-E): prior-session mean duration is in hist;
    # carry a causal planned end = t0 + prior mean duration, where t0=0.
    hist = pd.read_parquet(
        LEGACY / "artifacts/review_20261108/hist_features_v3.parquet",
        columns=["session_id", "hist_dur_mean10"])
    df = df.merge(hist, on="session_id", how="left", validate="many_to_one")
    df["planned_rem_min"] = (df.hist_dur_mean10 - t).astype("float32")
    df["planned_frac"] = (t / df.hist_dur_mean10).astype("float32")

    keep = (["session_id", "pid", "fold", "role", "t_min", "at_risk",
             "lead_min", "follow_min", "sbp_now", "session_end"]
            + [f"h{int(lo)}_{int(hi)}" for lo, hi in BINS]
            + ["cut_since_min", "cut_next15", "cut_next30",
               "planned_rem_min", "planned_frac"])
    out = df[keep].copy()
    out.to_parquet(OUT / "cuffs.parquet", index=False)
    log(f"cuffs saved: {out.shape} -> {OUT / 'cuffs.parquet'}")
    return out


def build_anchors() -> pd.DataFrame:
    log("load anchors + store + hist + twin ...")
    store = pickle.load(open("artifacts/research/zhang_exam/store_v3.pkl", "rb"))
    anchors_base = pickle.load(open(
        LEGACY / "artifacts/review_20261107/task01/anchors_base.pkl", "rb"))
    pred = pd.read_parquet(
        LEGACY / "artifacts/review_20261108/predictions_outer_v2.parquet")
    hist = pd.read_parquet(
        LEGACY / "artifacts/review_20261108/hist_features_v3.parquet")
    twin = pd.read_parquet(LEGACY / "artifacts/cache/twin_state_v1.parquet")
    log(f"anchors {len(pred):,}")

    key = {(a["session_id"], round(float(a["t_anchor"]), 6)): a
           for a in anchors_base}
    hist_idx = {sid: i for i, sid in enumerate(hist.session_id)}
    hist_arr = hist[HIST8].to_numpy(np.float32)
    twin = twin.set_index("session_id")
    man = build_manifest(sorted({sid.rsplit("_", 1)[0] for sid in store}))
    fold = {p: r["outer_fold"] for p, r in man["patients"].items()}
    role = {p: r["inner_role"] for p, r in man["patients"].items()}

    n = len(pred)
    X = np.full((n, len(FEATS59) + len(UF13)), np.nan, np.float32)
    obs = np.full((n, 3), np.nan, np.float32)
    log("build anchor features ...")
    for i, row in enumerate(pred.itertuples(index=False)):
        sid, t = row.session_id, float(row.t_anchor)
        d = store.get(sid)
        if d is None:
            continue
        k = float(twin.loc[sid, "k_pat"]) if sid in twin.index else np.nan
        b = float(twin.loc[sid, "beta_pat"]) if sid in twin.index else np.nan
        r = causal_anchor_features(d, t, sid, k, b)
        if not r:
            continue
        hi = hist_idx.get(sid)
        if hi is not None:
            for j, c in enumerate(HIST8):
                r[c] = hist_arr[hi][j]
        X[i, :len(FEATS59)] = [r.get(f, np.nan) for f in FEATS59]
        a = key.get((sid, round(t, 6)))
        if a is not None and a["oracle_observable"]:
            uf = A.gbdt_uf_features(a["future"], float(a["reference_uf"]), 60)
            X[i, len(FEATS59):] = [uf.get(f, np.nan) for f in UF13]
        obs[i] = [row.observed_nadir, row.observed_30, row.observed_60]
        if (i + 1) % 10000 == 0:
            log(f"anchors {i + 1:,}/{n:,}")

    out = pd.DataFrame(X, columns=FEATS59 + UF13)
    out.insert(0, "session_id", pred.session_id.to_numpy())
    out.insert(1, "pid", pred.pid.to_numpy())
    out.insert(2, "fold", pred.pid.map(fold).to_numpy())
    out.insert(3, "role", pred.pid.map(role).to_numpy())
    out.insert(4, "t_anchor", pred.t_anchor.to_numpy())
    out.insert(5, "regime", pred.regime.to_numpy())
    out["obs_nadir"] = obs[:, 0]
    out["obs_30"] = obs[:, 1]
    out["obs_60"] = obs[:, 2]
    # fair targets sanity vs frozen artifact
    m = out.obs_nadir.notna() & out.sbp_now.notna()
    log(f"anchors built {out.shape}; obs_nadir mean {out.obs_nadir.mean():.2f}")
    out.to_parquet(OUT / "anchors.parquet", index=False)
    log(f"anchors saved -> {OUT / 'anchors.parquet'}")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-cuffs", action="store_true")
    ap.add_argument("--skip-anchors", action="store_true")
    a = ap.parse_args()
    if not a.skip_cuffs:
        build_cuffs()
    if not a.skip_anchors:
        build_anchors()
    log("done")
