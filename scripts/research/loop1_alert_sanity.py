"""Quick alert-policy sanity on dev folds using frozen per-cuff scores.

Reproduces the documented comparators (SBP<90 rule; SBP<98.88 + refractory)
and sweeps the model score channel with exact episode semantics.
"""
import numpy as np
import pandas as pd

P = r"D:/Project_files/CODE/Hackathon/HemoTwin/HemoTwin - Copy/artifacts/review_20261108/cuff_scores.parquet"
df = pd.read_parquet(P, columns=["fold", "policy", "session_id", "t_cuff",
                                 "sbp", "score_raw", "score_cal",
                                 "session_event", "event_time_min"])
df = df[(df.policy == "full") & (df.fold < 2)].copy()
df = df.sort_values(["session_id", "t_cuff"])
print("dev rows", len(df), "sessions", df.session_id.nunique())


def run_policy(df, thr=None, field=None, sbp_rule=None, refractory=60.0):
    """Exact task02 episode semantics. Returns timely/useful/burden."""
    idx = df.groupby("session_id", observed=True).indices
    sess_event = df.groupby("session_id", observed=True).session_event.first()
    sess_onset = df.groupby("session_id", observed=True).event_time_min.first()
    t_all = df.t_cuff.to_numpy()
    s_all = df[field].to_numpy() if field else None
    sbp_all = df.sbp.to_numpy()
    useful = timely = cfalse = indet = 0
    for sid, ii in idx.items():
        ev = int(sess_event.loc[sid]); onset = sess_onset.loc[sid]
        last = -1e18
        for j in ii:
            t = t_all[j]
            hit = False
            if t - last >= refractory:
                if thr is not None and s_all[j] >= thr:
                    hit = True
                if sbp_rule is not None and sbp_all[j] < sbp_rule:
                    hit = True
            if not hit:
                continue
            last = t
            if ev == 1 and np.isfinite(onset):
                lead = onset - t
                if 0 < lead <= 60:
                    useful += 1
                    if 15 <= lead <= 60:
                        timely += 1
                else:
                    indet += 1
            elif ev == 0:
                cfalse += 1
            else:
                indet += 1
    n = len(idx)
    n_event = int(sess_event.sum())
    return dict(timely_rate=timely / max(n_event, 1),
                useful_rate=useful / max(n_event, 1),
                burden=(cfalse + indet) / n,
                fires=useful + cfalse + indet,
                n_sessions=n, n_event=n_event)


print("== SBP<90 rule =="); print(run_policy(df, sbp_rule=90.0))
print("== SBP<98.88 rule =="); print(run_policy(df, sbp_rule=98.88))
for q in (0.90, 0.95, 0.98, 0.99, 0.995):
    thr = df.score_raw.quantile(q)
    r = run_policy(df, thr=thr, field="score_raw")
    print(f"== raw q{q} (thr {thr:.4f}) ==", {k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})
for q in (0.95, 0.98, 0.99, 0.995):
    thr = df.score_cal.quantile(q)
    if thr >= 0.9999:
        print(f"== cal q{q}: saturated at {thr}, skip"); continue
    r = run_policy(df, thr=thr, field="score_cal")
    print(f"== cal q{q} (thr {thr:.4f}) ==", {k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()})
