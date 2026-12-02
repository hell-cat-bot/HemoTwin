"""Leakage-free rerun of Zhang's exam on HEMOBP (62 vs 58 features).

Uses the exact cached exam features, splits (seed 20261202) and training
recipe of scripts/research/zhang_exam.py; drops the four actual-session-end
features in the clean arm. Reports session-random and patient-random results.
"""
import importlib.util
import json
import sys

import numpy as np
import pandas as pd

spec = importlib.util.spec_from_file_location("ze", "scripts/research/zhang_exam.py")
ze = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ze)

DROP = ["minutes_to_end", "elapsed_frac", "uf_required_Lh", "uf_gap_Lh"]
df = pd.read_parquet("artifacts/research/zhang_exam/exam_features.parquet")
print(f"exam rows {len(df):,}", flush=True)

out = {}
for name, feats in (("v3_62", ze.FEATS),
                    ("clean_58", [f for f in ze.FEATS if f not in DROP])):
    ze.FEATS = feats
    out[name] = {}
    for tag, key in (("sess_paper", "session_id"), ("pat_paper", "pid")):
        d = df[np.isfinite(df["label_paper"])].copy()
        d["label"] = d["label_paper"]
        d_fit, d_early, d_cal, d_test = ze.split_protocol(
            d, key, ze.SPLIT_SEED, f"{tag}_{name}")
        res, _, _ = ze.fit_predict(d_fit, d_early, d_cal, d_test,
                                   f"{tag}_{name}", seeds=ze.SEEDS)
        out[name][tag] = res
        print(name, tag, "AUROC", round(res["auroc"], 4),
              "CI", [round(x, 4) for x in res["auroc_ci"]],
              "AUPRC", round(res["auprc"], 4),
              "sens90", round(res["sens_at_spec90"], 4),
              "sess_sens78", round(res["session_sens_at_spec78"], 4),
              flush=True)

json.dump(out, open("artifacts/research/zhang_exam_clean.json", "w"),
          indent=2, default=float)
print("saved artifacts/research/zhang_exam_clean.json", flush=True)
