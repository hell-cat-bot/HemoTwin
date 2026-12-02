"""Alert failure diagnostics on TUNE (threshold is not re-selected here).

Decomposes event sessions into: timely fire, early-blocked (a fire at
lead>60 opened a refractory that swallowed the window), late-only
(useful but never timely), and missed. Also tests cheap heuristic rules.
"""
import json
import numpy as np
import pandas as pd
from pathlib import Path

OUT = Path("artifacts/research/loop1")
cs = pd.read_parquet(OUT / "alert_universe.parquet")
cuffs = pd.read_parquet(OUT / "cuffs.parquet",
                        columns=["session_id", "t_min", "role",
                                 "cut_since_min"])
cs = cs.merge(cuffs, on=["session_id", "t_min"], how="left",
              validate="one_to_one")
tune = cs[(cs.fold < 2) & (cs.role == "operating")].sort_values(
    ["session_id", "t_min"])
print("tune rows", len(tune), "sessions", tune.session_id.nunique())
THR = json.loads((OUT / "alert_selected.json").read_text())["thr"] \
    if (OUT / "alert_selected.json").exists() else 0.389

idx = tune.groupby("session_id", observed=True).indices
ev = tune.groupby("session_id", observed=True).session_event.first()
on = tune.groupby("session_id", observed=True).event_time_min.first()
t_all = tune.t_min.to_numpy(); sbp = tune.sbp.to_numpy()
pt = tune.p_timely.fillna(0).to_numpy(); pe = tune.p_early.fillna(0).to_numpy()
cut_since = tune.cut_since_min.to_numpy()

cats = dict(timely=0, early_block=0, late_only=0, missed=0, no_window=0,
            n_event=0, fires=0, lead_early=[])
for sid in tune.session_id.unique():
    ii = idx[sid]; e = int(ev.loc[sid]); onset = on.loc[sid]
    if e != 1:
        continue
    cats["n_event"] += 1
    leads = onset - t_all[ii]
    has_win = np.any((leads >= 15) & (leads <= 60))
    if not has_win:
        cats["no_window"] += 1
        continue
    last = -1e18; seen = False; got_timely = got_useful = False; fired_early = False
    for j in ii:
        t = t_all[j]; s = sbp[j]; lead = onset - t
        if s < 90:
            seen = True
            continue
        if seen:
            continue
        if t - last < 60:
            continue
        if pt[j] >= THR:
            last = t; cats["fires"] += 1
            if 0 < lead <= 60:
                got_useful = True
                if lead >= 15:
                    got_timely = True
            else:
                if lead > 60:
                    fired_early = True
    if got_timely:
        cats["timely"] += 1
    elif fired_early:
        cats["early_block"] += 1
        cats["lead_early"].append(lead)
    elif got_useful:
        cats["late_only"] += 1
    else:
        cats["missed"] += 1
print(json.dumps({k: v for k, v in cats.items() if k != "lead_early"},
                 indent=2, default=str))
n = cats["n_event"]
for k in ("timely", "early_block", "late_only", "missed", "no_window"):
    print(k, round(cats[k] / n, 4))
# timing quality at window cuffs
win_pt, win_pe, other_pt, other_pe = [], [], [], []
for sid in tune.session_id.unique():
    ii = idx[sid]; e = int(ev.loc[sid]); onset = on.loc[sid]
    if e != 1:
        continue
    leads = onset - t_all[ii]
    inw = (leads >= 15) & (leads <= 60)
    win_pt.extend(pt[ii][inw]); win_pe.extend(pe[ii][inw])
    other_pt.extend(pt[ii][~inw]); other_pe.extend(pe[ii][~inw])
print("mean p_timely at window cuffs", round(np.mean(win_pt), 4),
      "| mean p_early at window", round(np.mean(win_pe), 4))
print("mean p_timely at other cuffs", round(np.mean(other_pt), 4),
      "| mean p_early at other", round(np.mean(other_pe), 4))
# heuristic rules test on TUNE (timely / burden)
sessions = tune.session_id.unique()
n_sess = len(sessions)
nev = int(ev.loc[sessions].sum())

def run_rule(fn, name):
    useful = timely = cf = indet = 0
    for sid in sessions:
        ii = idx[sid]; e = int(ev.loc[sid]); onset = on.loc[sid]
        last = -1e18; seen = False
        for j in ii:
            t = t_all[j]; s = sbp[j]
            if s < 90:
                seen = True
                continue
            if seen or t - last < 60:
                continue
            if fn(j, s):
                last = t
                if e == 1 and np.isfinite(onset):
                    lead = onset - t
                    if 0 < lead <= 60:
                        useful += 1
                        if lead >= 15:
                            timely += 1
                    else:
                        indet += 1
                elif e == 0:
                    cf += 1
                else:
                    indet += 1
    print(f"{name}: timely {timely/nev:.4f} useful {useful/nev:.4f} "
          f"burden {(cf+indet)/n_sess:.4f}")

run_rule(lambda j, s: s < 96.5, "SBP<96.5")
run_rule(lambda j, s: s < 100, "SBP<100")
run_rule(lambda j, s: pt[j] >= 0.30, "model p>=0.30")
run_rule(lambda j, s: pt[j] >= 0.25 and pe[j] <= 0.25, "p>=.25 & pe<=.25")
run_rule(lambda j, s: pt[j] >= 0.30 and pe[j] <= 0.30, "p>=.30 & pe<=.30")
run_rule(lambda j, s: pt[j] >= 0.20 and pe[j] <= 0.10, "p>=.20 & pe<=.10")
run_rule(lambda j, s: pt[j] - pe[j] >= 0.15, "p-pe>=.15")
