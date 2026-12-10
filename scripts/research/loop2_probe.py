"""Loop-2 probe: how is UF logged relative to cuffs, and how much UF variation
is exogenous (prescription / goal-reached) rather than a nurse reaction?

Descriptive only. Reads the session store; writes nothing but stdout.

Usage: python scripts/research/loop2_probe.py [--n 8000]
"""
from __future__ import annotations

import argparse
import pickle
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
STORE = ROOT / "artifacts" / "research" / "zhang_exam" / "store_v3.pkl"
T0 = time.time()


def log(m):
    print(f"[{(time.time() - T0):6.1f}s] {m}", flush=True)


def main(n: int) -> None:
    log("loading store ...")
    store = pickle.load(open(STORE, "rb"))
    sids = sorted(store)
    log(f"sessions {len(sids):,}")
    d0 = store[sids[0]]
    print("keys:", {k: (type(v).__name__, getattr(v, "shape", None))
                    for k, v in d0.items()})
    rng = np.random.default_rng(7)
    pick = rng.choice(len(sids), size=min(n, len(sids)), replace=False)

    np.set_printoptions(linewidth=220, precision=2, suppress=True)
    for j in pick[:6]:
        d = store[sids[j]]
        print("\n==", sids[j], "goal", d.get("goal"), "pre", d.get("pre"),
              "dry", d.get("dry"), "measured_uf", d.get("measured_uf"))
        print(" et ", np.asarray(d["et"]))
        print(" es ", np.asarray(d["es"]))
        print(" mt ", np.asarray(d["mt"]))
        print(" muf", np.asarray(d["muf"]))
        print(" cum", np.asarray(d["cum_uf"]))

    gaps_m, gaps_e, n_m, n_e = [], [], [], []
    share_m_at_cuff = []
    n_levels, first_rate, last_rate = [], [], []
    goal_hit, min_rate_tail = 0, 0
    const_until = []
    cut_to_cuff = []          # minutes from nearest preceding cuff to a cut record
    step_up = step_dn = 0
    uf0_ok = []
    for j in pick:
        d = store[sids[j]]
        et = np.asarray(d["et"], float)
        mt = np.asarray(d["mt"], float)
        muf = np.asarray(d["muf"], float)
        cum = np.asarray(d["cum_uf"], float)
        if len(mt) < 3 or len(et) < 3:
            continue
        gaps_m.extend(np.diff(mt))
        gaps_e.extend(np.diff(et))
        n_m.append(len(mt))
        n_e.append(len(et))
        share_m_at_cuff.append(np.mean(np.isin(np.round(mt), np.round(et))))
        n_levels.append(len(np.unique(np.round(muf, 2))))
        first_rate.append(muf[0])
        last_rate.append(muf[-1])
        goal = d.get("goal")
        if goal is not None and np.isfinite(goal) and goal > 0.3:
            if np.nanmax(cum) >= 0.97 * goal:
                goal_hit += 1
                if muf[-1] <= 0.15:
                    min_rate_tail += 1
        dm = np.diff(muf)
        chg = np.where(np.abs(dm) > 0.1)[0]
        const_until.append(mt[chg[0] + 1] if len(chg) else np.inf)
        step_dn += int((dm < -0.1).sum())
        step_up += int((dm > 0.1).sum())
        for i in np.where(dm < -0.1)[0]:
            t_c = mt[i + 1]
            prev = et[et <= t_c]
            if len(prev):
                cut_to_cuff.append(t_c - prev[-1])
        uf0_ok.append(muf[0])

    q = lambda a, p: np.round(np.quantile(np.asarray(a, float), p), 2)
    P = [0.05, 0.25, 0.5, 0.75, 0.95]
    print("\n--- cadence ---")
    print("machine records/session", q(n_m, P), "cuffs/session", q(n_e, P))
    print("machine gap min", q(gaps_m, P), "cuff gap min", q(gaps_e, P))
    print("share of machine records at a cuff minute", q(share_m_at_cuff, P))
    print("\n--- UF programme ---")
    print("distinct UF levels/session", q(n_levels, P))
    print("first rate", q(first_rate, P), "last rate", q(last_rate, P))
    print(f"goal reached (cum>=97% goal): {goal_hit}/{len(n_m)}; of those "
          f"ending at <=0.15 L/h: {min_rate_tail}")
    cu = np.asarray(const_until)
    print("first UF change minute", q(cu[np.isfinite(cu)], P),
          "| never changes:", float(np.mean(~np.isfinite(cu))))
    print("share with constant UF through 60/90/120 min:",
          [round(float(np.mean(cu > m)), 3) for m in (60, 90, 120)])
    print(f"step-downs {step_dn}  step-ups {step_up}")
    print("cut record minus last cuff (min)", q(cut_to_cuff, P),
          "| share within 2 min of a cuff:",
          round(float(np.mean(np.asarray(cut_to_cuff) <= 2.0)), 3))
    log("done")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=8000)
    main(ap.parse_args().n)
