"""Give the HemoTwin v3 crash model the same exam as Zhang et al. (NDT 2023).

Paper being replicated
----------------------
Zhang H, Wang LC, Chaudhuri S, et al. Real-time prediction of intradialytic
hypotension using machine learning and cloud computing infrastructure.
Nephrol Dial Transplant. 2023;38(7):1761-1769. doi:10.1093/ndt/gfad070.
PMID 37055366, PMCID PMC10310501.

Their exam (Methods + Results):
  * unit of analysis: every intradialytic SBP measurement
    ("whenever intradialytic SBP was measured ... a patient's IDH risk within
    the next 15-75 min was computed");
  * label: IDH = SBP < 90 mmHg within the next (t+15, t+75] minutes;
  * split A (headline): dialysis sessions randomly split 80/20
    (test: 8,532 sessions; AUROC 0.887 [0.881-0.892], AUPRC 0.334);
  * split B (sensitivity): patients randomly split 80/20
    (139 test patients; AUROC 0.876 [0.870-0.882]);
  * operating point: per-SBP sensitivity 0.65 at specificity 0.90;
  * session level: sensitivity 0.734 at specificity 0.780 (threshold 0.09).

This script rebuilds the HemoTwin v3 pipeline (62 features, 3-seed LightGBM,
isotonic calibration - the pipeline that produced AUROC 0.923 on our own
15-60 min patient-disjoint exam) and retrains it under Zhang's exam
conditions on HEMOBP, then evaluates the same metrics.

Also runs a harness sanity check: reproduce our own original exam
(patient-disjoint 70/15/15, first onset in (t+15, t+60]) with the same
rebuilt features and compare with the documented 0.9228.

Usage:
  python scripts/research/zhang_exam.py --stage features [--smoke]
  python scripts/research/zhang_exam.py --stage train [--protocols sess,pat,orig] [--smoke]
  python scripts/research/zhang_exam.py --stage all          (default)

Outputs (gitignored): artifacts/research/zhang_exam/
  store_v3.pkl              rebuilt session store (weights + machine log)
  exam_features.parquet     features for all scorable cuffs
  results.json / results_*.json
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

import lightgbm as lgb  # noqa: E402
from sklearn.isotonic import IsotonicRegression  # noqa: E402
from sklearn.metrics import (average_precision_score, brier_score_loss,  # noqa: E402
                             roc_auc_score, roc_curve)

from src.config import CONFIG  # noqa: E402
from src.event_model import cap_negatives  # noqa: E402
from src.features import causal_anchor_features  # noqa: E402
# (original exam anchors are read from the frozen v3 tr/va/te frames)
from src.metrics import bootstrap_ci, ece  # noqa: E402

# ---------------------------------------------------------------------------
# Paths and frozen definitions
# ---------------------------------------------------------------------------
LEGACY = Path(r"D:/Project_files/CODE/Hackathon/HemoTwin/HemoTwin - Copy")
ART = ROOT / "artifacts" / "research" / "zhang_exam"
META = json.loads((ROOT / "models" / "event_model_v3" / "v3_meta.json").read_text())
FEATS = META["features"]
HIST8 = ["hist_idh_rate10", "hist_mean_nadir3", "hist_mean_nadir10",
         "hist_prev_nadir", "hist_mean_first_sbp3", "hist_early_crash10",
         "hist_last_idh", "hist_n_sessions"]

SBP_FLOOR = 90.0
EXAM_LO, EXAM_HI = 15.0, 75.0          # Zhang prediction window
SPLIT_SEED = 20261202
SEEDS = (42, 43, 44)

# Reported by Zhang et al. 2023 (for the comparison table)
ZHANG = {
    "auroc_session_split": 0.887, "auroc_session_ci": [0.881, 0.892],
    "auprc_session_split": 0.334,
    "auroc_patient_split": 0.876, "auroc_patient_ci": [0.870, 0.882],
    "sens_at_spec90": 0.65,
    "session_sens_at_0.09": 0.734, "session_spec_at_0.09": 0.780,
    "n_test_sessions_session_split": 8532,
    "idh_session_rate": 0.162,
}
OUR_15_60_HEADLINE = 0.922797605524585


def log(msg: str) -> None:
    print(msg, flush=True)


def fmt(sec: float) -> str:
    sec = max(0, int(round(sec)))
    if sec >= 3600:
        return f"{sec // 3600}h{(sec % 3600) // 60:02d}m{sec % 60:02d}s"
    return f"{sec // 60}m{sec % 60:02d}s"


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------
def load_inputs() -> dict:
    log("[load] session store (rebuilt from raw HEMOBP) ...")
    store = pickle.load(open(ART / "store_v3.pkl", "rb"))
    log(f"[load] store: {len(store):,} sessions")
    anchors = pd.read_parquet(
        LEGACY / "artifacts/review_20261108/cache/online_cuffs.parquet")
    ev = pd.read_parquet(
        LEGACY / "artifacts/review_20261107/task00/events_slim.parquet")
    ev = (ev.drop_duplicates(["session_id", "t_min"])
            .sort_values(["session_id", "t_min"]))
    hist = pd.read_parquet(
        LEGACY / "artifacts/review_20261108/hist_features_v3.parquet")
    ts = pd.read_parquet(
        LEGACY / "artifacts/cache/twin_state_v1.parquet")
    log(f"[load] online cuffs: {len(anchors):,} | events: {len(ev):,} | "
        f"sessions: {anchors.session_id.nunique():,}")
    return {"store": store, "anchors": anchors, "ev": ev,
            "hist": hist, "twin": ts}


# ---------------------------------------------------------------------------
# Feature build (62 v3 features for every scorable cuff)
# ---------------------------------------------------------------------------
def build_exam_features(inputs: dict, smoke: bool) -> pd.DataFrame:
    store, anchors = inputs["store"], inputs["anchors"]
    ev, hist, twin = inputs["ev"], inputs["hist"], inputs["twin"]

    if smoke:
        rng = np.random.default_rng(1)
        sids = np.asarray(anchors.session_id.unique(), dtype=object)
        keep = set(rng.choice(sids, size=min(2000, len(sids)), replace=False))
        anchors = anchors[anchors.session_id.isin(keep)].copy()
        log(f"[features] smoke mode: {len(keep)} sessions, {len(anchors):,} cuffs")

    anchors = anchors.sort_values(["session_id", "t_min"]).reset_index(drop=True)
    n = len(anchors)
    X = np.full((n, len(FEATS)), np.nan, dtype=np.float32)
    fidx = {f: j for j, f in enumerate(FEATS)}

    twin = twin.set_index("session_id")
    hist_idx = {sid: i for i, sid in enumerate(hist.session_id)}
    hist_arr = hist[HIST8].to_numpy(np.float32)
    sess_end = ev.groupby("session_id", observed=True).t_min.max()

    sid_out = anchors.session_id.to_numpy().astype(object)
    pid_out = anchors.pid.to_numpy().astype(object)
    t_out = anchors.t_min.to_numpy(np.float32)
    n_earlier_out = anchors.n_earlier.to_numpy(np.int16)
    post_out = anchors.is_post_onset.to_numpy(bool)
    onset_out = anchors.onset_min.to_numpy(np.float32)

    t0 = time.time()
    row = 0
    n_sessions = anchors.session_id.nunique()
    done_sessions = 0
    matched_sessions = 0
    t_last = time.time()
    for sid, g in anchors.groupby("session_id", sort=False, observed=True):
        done_sessions += 1
        d = store.get(sid)
        if d is None:
            row += len(g)
        else:
            matched_sessions += 1
            k = float(twin.loc[sid, "k_pat"]) if sid in twin.index else np.nan
            b = float(twin.loc[sid, "beta_pat"]) if sid in twin.index else np.nan
            hi = hist_idx.get(sid)
            dur = float(np.asarray(d["et"], float)[-1])
            for a in g.itertuples(index=False):
                r = causal_anchor_features(d, float(a.t_min), sid, k, b)
                if r:
                    # Duration-derived features (present in the v3 model,
                    # removed from current features.py; reconstructed exactly)
                    rem_h = (dur - float(a.t_min)) / 60.0
                    r["elapsed_frac"] = float(a.t_min) / dur if dur > 0 else np.nan
                    r["minutes_to_end"] = dur - float(a.t_min)
                    goal = d.get("goal")
                    cum, ufn = r.get("cum_uf_L"), r.get("uf_Lh")
                    ok = (goal is not None and np.isfinite(goal)
                          and np.isfinite(cum) and rem_h > 0.05)
                    req = ((goal - cum) / rem_h) if ok else np.nan
                    r["uf_required_Lh"] = req
                    r["uf_gap_Lh"] = (req - ufn) if (np.isfinite(req)
                                                     and np.isfinite(ufn)) else np.nan
                    if hi is not None:
                        hrow = hist_arr[hi]
                        for j, c in enumerate(HIST8):
                            r[c] = hrow[j]
                    X[row] = [r.get(f, np.nan) for f in FEATS]
                row += 1
        if done_sessions % 5000 == 0:
            el = time.time() - t0
            eta = el / done_sessions * (n_sessions - done_sessions)
            log(f"[features] {done_sessions:,}/{n_sessions:,} sessions "
                f"({100*done_sessions/n_sessions:.1f}%) | rows {row:,}/{n:,} | "
                f"matched {100*matched_sessions/max(done_sessions,1):.1f}% | "
                f"ETA {fmt(eta)}")

    el = time.time() - t0
    log(f"[features] done in {fmt(el)} | store-matched sessions "
        f"{matched_sessions:,}/{n_sessions:,}")

    df = pd.DataFrame(X, columns=FEATS)
    df.insert(0, "session_id", sid_out)
    df.insert(1, "pid", pid_out)
    df.insert(2, "t_min", t_out)
    df.insert(3, "n_earlier", n_earlier_out)
    df.insert(4, "is_post_onset", post_out)
    df.insert(5, "onset_first", onset_out)
    df.insert(6, "session_end", df.session_id.map(sess_end).astype(np.float32))
    return df


# ---------------------------------------------------------------------------
# Zhang label: SBP<90 in (t+15, t+75]
# ---------------------------------------------------------------------------
def add_zhang_labels(df: pd.DataFrame, ev: pd.DataFrame) -> pd.DataFrame:
    """Two label variants of the same Zhang task.

    label_cov   : negative requires the session observed past t+75 (honest;
                  anchors with no follow-up are censored, never labelled 0).
    label_paper : every scorable measurement labelled 0/1 from recorded data,
                  no censoring - the way the paper's recorded-data pipeline
                  necessarily behaves. Closest to Zhang's reported unit.
    """
    ev = ev.sort_values(["session_id", "t_min"])
    below = (ev[ev.sbp < SBP_FLOOR].groupby("session_id", observed=True)
             .t_min.apply(lambda s: np.sort(s.unique()).astype(np.float64)))
    below = {sid: arr for sid, arr in below.items()}
    lab_cov = np.full(len(df), np.nan, np.float32)
    lab_paper = np.zeros(len(df), np.float32)
    t = df.t_min.to_numpy(np.float64)
    end = df.session_end.to_numpy(np.float64)
    for sid, idx in df.groupby("session_id", observed=True).indices.items():
        bt = below.get(sid)
        tt = t[idx]
        if bt is None or len(bt) == 0:
            pos = np.zeros(len(idx), bool)
        else:
            k = np.searchsorted(bt, tt + EXAM_LO, side="right")
            in_range = k < len(bt)
            pos = np.zeros(len(idx), bool)
            pos[in_range] = bt[k[in_range]] <= tt[in_range] + EXAM_HI
        lab_paper[idx] = pos.astype(np.float32)
        ok_neg = (~pos) & (np.isfinite(end[idx]) & (end[idx] >= tt + EXAM_HI))
        lab_cov[idx] = np.where(pos, 1.0, np.where(ok_neg, 0.0, np.nan))
    df = df.copy()
    df["label_cov"] = lab_cov
    df["label_paper"] = lab_paper
    n = len(df)
    log(f"[labels] anchors {n:,}")
    for name, lab in (("coverage", lab_cov), ("paper", lab_paper)):
        ok = np.isfinite(lab)
        npos = int(np.nansum(lab))
        log(f"[labels] {name:8s}: labelled {int(ok.sum()):,} "
            f"({100*ok.mean():.1f}%) | positives {npos:,} "
            f"({100*npos/max(int(ok.sum()),1):.2f}%)")
    return df


# ---------------------------------------------------------------------------
# Training (same recipe that produced the v3 0.923 artifact)
# ---------------------------------------------------------------------------
class _RoundProgress:
    def __init__(self, tag: str, max_rounds: int, every: int = 100):
        self.tag, self.max_rounds, self.every = tag, max_rounds, every
        self.t0 = time.time()
        self.last = 0
        self.metrics: dict[str, float] = {}

    def __call__(self, env) -> None:
        it = env.iteration + 1
        for item in env.evaluation_result_list:
            self.metrics[str(item[1])] = float(item[2])
        if it - self.last >= self.every or it >= self.max_rounds:
            self.last = it
            el = time.time() - self.t0
            eta = el / it * (self.max_rounds - it) if it else 0.0
            log(f"[{self.tag}] round {it}/{self.max_rounds} "
                f"({100*it/self.max_rounds:.0f}%) | "
                f"valid auc={self.metrics.get('auc', float('nan')):.4f} "
                f"ap={self.metrics.get('average_precision', float('nan')):.4f} | "
                f"ETA {fmt(eta)}")


def train_ensemble(fit_df: pd.DataFrame, early_df: pd.DataFrame,
                   tag: str, seeds=SEEDS, max_rounds: int | None = None):
    feats = FEATS
    max_rounds = CONFIG["MAX_ROUNDS"] if max_rounds is None else max_rounds
    fit = cap_negatives(fit_df, CONFIG["MAX_NEG_ANCHORS_PER_SESSION_TRAIN"],
                        seed=42)
    log(f"[{tag}] fit rows {len(fit):,} (from {len(fit_df):,}) | "
        f"early {len(early_df):,} | positives(fit) {int(fit.label.sum()):,}")
    ytr = fit.label.to_numpy(int)
    yva = early_df.label.to_numpy(int)
    spw = min((ytr == 0).sum() / max((ytr == 1).sum(), 1),
              CONFIG["SCALE_POS_WEIGHT_CAP"])
    boosters, iters = [], []
    for si, seed in enumerate(seeds, 1):
        params = dict(objective="binary",
                      learning_rate=CONFIG["LEARNING_RATE"],
                      num_leaves=CONFIG["NUM_LEAVES"],
                      min_child_samples=CONFIG["MIN_CHILD_SAMPLES"],
                      feature_fraction=CONFIG["FEATURE_FRACTION"],
                      bagging_fraction=CONFIG["BAGGING_FRACTION"],
                      bagging_freq=1, scale_pos_weight=spw,
                      metric=["average_precision", "auc"],
                      verbosity=-1, seed=seed)
        dtr = lgb.Dataset(fit[feats], label=ytr)
        dva = lgb.Dataset(early_df[feats], label=yva, reference=dtr)
        cbs = [lgb.early_stopping(CONFIG["EARLY_STOPPING"], verbose=False),
               lgb.log_evaluation(0),
               _RoundProgress(f"{tag} seed {si}/{len(seeds)}", max_rounds)]
        booster = lgb.train(params, dtr, num_boost_round=max_rounds,
                            valid_sets=[dva], callbacks=cbs)
        boosters.append(booster)
        iters.append(_best_iter(booster))
        log(f"[{tag}] seed {seed} used {iters[-1]} rounds")
    return boosters, iters


def _best_iter(booster) -> int:
    bi = int(getattr(booster, "best_iteration", 0) or 0)
    return bi if bi > 0 else int(booster.current_iteration())


def raw_predict(boosters, df: pd.DataFrame) -> np.ndarray:
    return np.mean([b.predict(df[FEATS], num_iteration=_best_iter(b))
                    for b in boosters], axis=0)


def evaluate(df: pd.DataFrame, raw: np.ndarray, prob: np.ndarray) -> dict:
    y = df.label.to_numpy(int)
    out: dict = {
        "n": int(len(df)), "prevalence": float(y.mean()),
        "auroc": float(roc_auc_score(y, raw)),
        "auprc": float(average_precision_score(y, raw)),
        "brier": float(brier_score_loss(y, np.clip(prob, 0, 1))),
        "ece": float(ece(y, np.clip(prob, 0, 1))),
    }
    lo, hi = bootstrap_ci(y, raw, df.pid.to_numpy(), n_boot=200,
                          seed=SPLIT_SEED)
    out["auroc_ci"] = [float(lo), float(hi)]

    fpr, tpr, thr = roc_curve(y, raw)
    ok = fpr <= 0.1000001
    out["sens_at_spec90"] = float(tpr[ok].max())
    tau90 = float(thr[ok][np.argmax(tpr[ok])])
    out["tau_spec90"] = tau90

    # session-level: max anchor score per session, IDH = session has SBP<90
    d = df[["session_id", "pid", "onset_first"]].copy()
    d["raw"] = raw
    grp = d.groupby("session_id", observed=True)
    sess = pd.DataFrame({
        "score": grp.raw.max(),
        "pid": grp.pid.first(),
        "idh": grp.onset_first.first().notna(),
    })
    out["session_n"] = int(len(sess))
    out["session_idh_rate"] = float(sess.idh.mean())
    out["session_auroc"] = (float(roc_auc_score(sess.idh, sess.score))
                            if sess.idh.nunique() == 2 else float("nan"))
    flagged90 = sess.score >= tau90
    out["session_sens_at_spec90"] = float(flagged90[sess.idh].mean())
    out["session_spec_at_spec90"] = float((~flagged90[~sess.idh]).mean())

    fpr_s, tpr_s, thr_s = roc_curve(sess.idh, sess.score)
    ok_s = fpr_s <= 0.2200001          # Zhang: session specificity 0.780
    out["session_sens_at_spec78"] = float(tpr_s[ok_s].max())
    out["session_tau_spec78"] = float(thr_s[ok_s][np.argmax(tpr_s[ok_s])])
    out["session_spec_at_spec78"] = float(1.0 - fpr_s[ok_s][np.argmax(tpr_s[ok_s])])
    return out


def fit_predict(fit_df, early_df, cal_df, test_df, tag, seeds=SEEDS,
                max_rounds=None) -> dict:
    t0 = time.time()
    boosters, iters = train_ensemble(fit_df, early_df, tag, seeds=seeds,
                                     max_rounds=max_rounds)
    raw_cal = raw_predict(boosters, cal_df)
    iso = IsotonicRegression(out_of_bounds="clip").fit(
        raw_cal, cal_df.label.to_numpy(int))
    raw_te = raw_predict(boosters, test_df)
    prob_te = np.clip(iso.predict(raw_te), 0.0, 1.0)
    res = evaluate(test_df, raw_te, prob_te)
    res["best_iters"] = iters
    res["runtime_s"] = round(time.time() - t0, 1)
    log(f"[{tag}] TEST n={res['n']:,} prev={res['prevalence']:.3f} | "
        f"AUROC {res['auroc']:.4f} [{res['auroc_ci'][0]:.4f}-"
        f"{res['auroc_ci'][1]:.4f}] | AUPRC {res['auprc']:.4f} | "
        f"sens@spec90 {res['sens_at_spec90']:.3f} | "
        f"session {res['session_sens_at_spec78']:.3f}@"
        f"{res['session_spec_at_spec78']:.3f}")
    return res, boosters, iso


def save_model(boosters, iso, tag: str) -> None:
    d = ART / "models"
    d.mkdir(parents=True, exist_ok=True)
    files = []
    for i, b in enumerate(boosters):
        p = d / f"{tag}_m{i}.txt"
        b.save_model(str(p))
        files.append(p.name)
    (d / f"{tag}_isotonic.json").write_text(json.dumps({
        "x": iso.X_thresholds_.tolist(), "y": iso.y_thresholds_.tolist()}))
    (d / f"{tag}_meta.json").write_text(json.dumps({
        "features": FEATS, "files": files,
        "exam": "Zhang 2023: SBP<90 in (t+15,t+75], per SBP measurement",
    }, indent=2))


# ---------------------------------------------------------------------------
# Split protocols
# ---------------------------------------------------------------------------
def _roles(df: pd.DataFrame, key: str, seed: int):
    keys = np.asarray(df[key].unique(), dtype=object)
    rng = np.random.default_rng(seed)
    rng.shuffle(keys)
    n_test = int(round(0.2 * len(keys)))
    test = set(keys[:n_test])
    pool = np.asarray(keys[n_test:], dtype=object)
    rng.shuffle(pool)
    n = len(pool)
    n_e = int(round(0.1 * n))
    n_c = int(round(0.1 * n))
    early, cal = set(pool[:n_e]), set(pool[n_e:n_e + n_c])
    fit = set(pool[n_e + n_c:])
    return fit, early, cal, test


def split_protocol(df: pd.DataFrame, key: str, seed: int, tag: str):
    n_pos_by = df.groupby(key, observed=True).label.max().sum()
    log(f"[{tag}] {key}s with >=1 positive: {int(n_pos_by):,}")
    fit, early, cal, test = _roles(df, key, seed)
    d_fit = df[df[key].isin(fit)]
    d_early = df[df[key].isin(early)]
    d_cal = df[df[key].isin(cal)]
    d_test = df[df[key].isin(test)]
    for name, d in (("fit", d_fit), ("early", d_early),
                    ("cal", d_cal), ("test", d_test)):
        log(f"[{tag}] {name:5s}: {len(d):8,d} anchors | "
            f"{d.session_id.nunique():6,d} sessions | "
            f"{d.pid.nunique():4d} patients | pos {100*d.label.mean():.2f}%")
    assert not (fit & test) and not (fit & early) and not (early & cal)
    return d_fit, d_early, d_cal, d_test


# ---------------------------------------------------------------------------
# Harness sanity check: our original 15-60 patient-disjoint exam
# ---------------------------------------------------------------------------
def original_exam(inputs: dict, feat_df: pd.DataFrame, smoke: bool,
                  max_rounds=None) -> dict:
    """Same exam as the documented 0.9228: original v3 anchors, labels
    (first onset in (t+15,t+60]) and patient-disjoint 70/15/15 split, with
    the rebuilt feature builder. Isolates feature-pipeline differences."""
    log("[orig] loading the original v3 exam frames (tr/va/te_fvv3) ...")
    feat_only = feat_df[["session_id", "t_min"] + FEATS]

    def _load(name):
        d = pd.read_parquet(LEGACY / f"artifacts/cache/{name}_fvv3.parquet",
                            columns=["session_id", "pid", "t_min", "label",
                                     "onset_min"])
        d = d.rename(columns={"onset_min": "onset_first"})
        return d.merge(feat_only, on=["session_id", "t_min"], how="left")

    tr, va, te = _load("tr"), _load("va"), _load("te")
    for name, d in (("train", tr), ("val", va), ("test", te)):
        miss = int(d[FEATS[0]].isna().sum())
        log(f"[orig] {name:5s}: {len(d):8,d} anchors | missing features "
            f"{miss:,} | pos {100*d.label.mean():.2f}%")
    tr = tr[tr[FEATS[0]].notna()].reset_index(drop=True)
    va = va[va[FEATS[0]].notna()].reset_index(drop=True)
    te = te[te[FEATS[0]].notna()].reset_index(drop=True)
    if smoke:
        for name, d in (("fit", tr), ("early", va), ("test", te)):
            log(f"[orig] smoke {name}: {len(d):,} anchors")
    if min(len(tr), len(va), len(te)) == 0 or va.label.nunique() < 2:
        log("[orig] smoke sample too small; skipping sanity check")
        return {"skipped": True}
    res, boosters, iso = fit_predict(tr, va, va, te, "orig_15_60",
                                     seeds=(42,) if smoke else SEEDS,
                                     max_rounds=max_rounds)
    res["documented_headline_auroc"] = OUR_15_60_HEADLINE
    res["delta_vs_headline"] = res["auroc"] - OUR_15_60_HEADLINE
    return res


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["features", "train", "all"],
                    default="all")
    ap.add_argument("--protocols",
                    default="sess_paper,pat_paper,sess_cov,orig")
    ap.add_argument("--smoke", action="store_true")
    args = ap.parse_args()

    ART.mkdir(parents=True, exist_ok=True)
    inputs = load_inputs()

    feat_path = ART / ("exam_features_smoke.parquet" if args.smoke
                       else "exam_features.parquet")
    if args.stage in ("features", "all") or not feat_path.exists():
        df = build_exam_features(inputs, args.smoke)
        df = add_zhang_labels(df, inputs["ev"])
        df.to_parquet(feat_path, index=False)
        log(f"[features] saved {feat_path} ({len(df):,} rows)")
    else:
        df = pd.read_parquet(feat_path)
        log(f"[features] loaded cached {feat_path} ({len(df):,} rows)")

    if args.stage == "features":
        return

    results = {"zhang_2023": ZHANG,
               "exam": {"label": "SBP<90 in (t+15,t+75]",
                        "unit": "every scorable SBP measurement",
                        "split_seed": SPLIT_SEED,
                        "labels": {}},
               "protocols": {}}
    for lcol in ("label_paper", "label_cov"):
        lab = df[lcol].to_numpy(float)
        ok = np.isfinite(lab)
        results["exam"]["labels"][lcol] = {
            "n": int(ok.sum()), "positives": int(np.nansum(lab)),
            "prevalence": float(np.nansum(lab) / max(int(ok.sum()), 1))}
    protocols = [p.strip() for p in args.protocols.split(",") if p.strip()]

    # tag: (split key, label column, n_seeds)
    plan = {"sess_paper": ("session_id", "label_paper", len(SEEDS)),
            "pat_paper": ("pid", "label_paper", len(SEEDS)),
            "sess_cov": ("session_id", "label_cov", 1)}
    t0 = time.time()
    for tag, (key, lcol, n_seed) in plan.items():
        if tag not in protocols:
            continue
        d = df[np.isfinite(df[lcol])].copy()
        d["label"] = d[lcol]
        log(f"\n===== Zhang exam '{tag}': random 80/20 by {key}, "
            f"label {lcol} =====")
        d_fit, d_early, d_cal, d_test = split_protocol(d, key, SPLIT_SEED,
                                                       tag)
        res, boosters, iso = fit_predict(
            d_fit, d_early, d_cal, d_test, f"zhang_{tag}",
            seeds=SEEDS[:n_seed] if not args.smoke else (42,),
            max_rounds=120 if args.smoke else None)
        res["split"] = f"random 80/20 by {key}; roles 80/10/10 by {key}"
        res["label_variant"] = lcol
        results["protocols"][tag] = res
        save_model(boosters, iso, f"zhang_{tag}")
        (ART / f"results_{tag}.json").write_text(json.dumps(res, indent=2))

    if "orig" in protocols:
        log("\n===== Harness sanity: our original 15-60 patient-disjoint exam "
            "=====")
        results["protocols"]["orig_15_60"] = original_exam(
            inputs, df, args.smoke,
            max_rounds=120 if args.smoke else None)

    results["total_runtime_s"] = round(time.time() - t0, 1)
    out = ART / ("results_smoke.json" if args.smoke else "results.json")
    out.write_text(json.dumps(results, indent=2))
    log(f"\n[done] results -> {out} | total run {fmt(results['total_runtime_s'])}")


if __name__ == "__main__":
    main()
