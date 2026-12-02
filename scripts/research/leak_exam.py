"""Exact leakage test on the frozen v3 exam split (the 0.9228 split).

Trains the documented v3 recipe (3 seeds, capped negatives, early stop on the
frozen va frame) on tr_fvv3 with 62 vs 58 features and reports raw AUROC on
te_fvv3. Isotonic is monotone and does not change AUROC.
"""
import json
import sys

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

sys.path.insert(0, ".")
from src.config import CONFIG  # noqa: E402
from src.event_model import cap_negatives  # noqa: E402

L = r"D:/Project_files/CODE/Hackathon/HemoTwin/HemoTwin - Copy/artifacts/cache"
tr = pd.read_parquet(L + "/tr_fvv3.parquet")
va = pd.read_parquet(L + "/va_fvv3.parquet")
te = pd.read_parquet(L + "/te_fvv3.parquet")
FEATS = json.loads(open("models/event_model_v3/v3_meta.json").read())["features"]
DROP = ["minutes_to_end", "elapsed_frac", "uf_required_Lh", "uf_gap_Lh"]
print("frames", len(tr), len(va), len(te), "feats", len(FEATS), flush=True)

for name, feats in (("v3_62", FEATS),
                    ("clean_58", [f for f in FEATS if f not in DROP])):
    fit = cap_negatives(tr, CONFIG["MAX_NEG_ANCHORS_PER_SESSION_TRAIN"], seed=42)
    y = fit.label.to_numpy(int)
    yv = va.label.to_numpy(int)
    spw = min((y == 0).sum() / max((y == 1).sum(), 1),
              CONFIG["SCALE_POS_WEIGHT_CAP"])
    preds, iters = [], []
    for seed in (42, 43, 44):
        p = dict(objective="binary",
                 learning_rate=CONFIG["LEARNING_RATE"],
                 num_leaves=CONFIG["NUM_LEAVES"],
                 min_child_samples=CONFIG["MIN_CHILD_SAMPLES"],
                 feature_fraction=CONFIG["FEATURE_FRACTION"],
                 bagging_fraction=CONFIG["BAGGING_FRACTION"],
                 bagging_freq=1, scale_pos_weight=spw, metric=["auc"],
                 verbosity=-1, seed=seed, num_threads=8)
        dtr = lgb.Dataset(fit[feats], label=y)
        dva = lgb.Dataset(va[feats], label=yv, reference=dtr)
        b = lgb.train(p, dtr, CONFIG["MAX_ROUNDS"], valid_sets=[dva],
                      callbacks=[lgb.early_stopping(CONFIG["EARLY_STOPPING"],
                                                    verbose=False)])
        bi = b.best_iteration or b.current_iteration()
        preds.append(b.predict(te[feats], num_iteration=bi))
        iters.append(int(bi))
    raw = np.mean(preds, axis=0)
    yt = te.label.to_numpy(int)
    print(name, "AUROC", round(float(roc_auc_score(yt, raw)), 4),
          "iters", iters, flush=True)
    np.save(f"artifacts/research/leak_pred_{name}.npy", raw)
print("done", flush=True)
