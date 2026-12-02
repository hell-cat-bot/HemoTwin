# HemoTwin plan review 1

## 1) Problems, omissions, and order for the remaining 4 hours

- **Freeze fold 2 and the analysis contract now.** “Once per segment” still permits repeated looks and selective claims. Freeze feature lists, anchor populations, primary endpoints, thresholds, and one confirmation script before any fold-2 output.
- **EXP-E is not optional.** Actual-session-end features must be removed even if AUROC falls by >0.01; performance loss does not make leakage acceptable. Planned duration is valid only if documented at the anchor; otherwise use missingness, not retrospective typical duration computed using the current session.
- **EXP-C’s gate is not dominance over SBP<90:** 22% timely at 0.20 burden trades +1.8 percentage points for +0.029 non-useful episodes/session. Add a matched-burden comparison and fold-2 recomputation of both policies.
- **EXP-D mixes three claims.** Temporal transport, interval calibration, and event AUROC drift need separate populations and endpoints. “90±2%” is not a valid coverage test; report coverage, interval width, and a binomial/clustered CI.
- EXP-A is already sufficiently supported for a descriptive report; further controller curves are secondary.

**Order:** (1) EXP-E feature freeze; (2) the cheap EXP-C kill test in §6, then one hazard model only if it passes; (3) EXP-B with reduced targets and one frozen stacking design; (4) residual split-conformal intervals for the selected forecast; (5) temporal validation only if time remains. Use one model family/small grid, no model zoo, and reserve final runtime for fold 2. Do not weaken a gate after seeing EVAL.

## 2) EXP-B: leakage-free stacking protocol

**Targets.** At anchor *t*, compute the existing summaries solely from machine UF in *(t,t+60]*. `horizon_min=60` is set deterministically. Learn the other targets from the 59 causal features; derive `uf_cum_h=(h/60)*uf_mean_h` and `uf_reduction_ref_h=1-uf_mean_h/reference_uf` where defined, reducing computation and enforcing consistency. The reference UF is the pre-anchor median. Never use observed future UF as a predictor, imputation value, or sample-weight proxy.

**Cross-fitting.** For each outer dev evaluation fold, use patient-disjoint inner four-fold cross-fitting within its training fold. Train the UF-policy models on inner-train anchors and predict inner-held-out anchors. Train the nadir model on **59 causal + out-of-fold predicted UF summaries**, never observed summaries. Refit the policy on all outer-training data and predict the outer-test UF block; apply the nadir model to 59+predicted features. Freeze hyperparameters within this nesting. For fold 2, repeat cross-fitting on combined folds 0+1, refit policy on all dev data, and score fold 2 once.

**Unavailable future UF.** Exclude those anchors only from policy-target fitting because their labels are unobserved. Still generate causal policy predictions for them and retain them in nadir training/evaluation when the nadir outcome is valid. Report availability and compare causal covariates by availability; add a causal-only censoring-model/IPCW sensitivity if selection is material.

| Comparison | Training UF input | Test UF input | Population/role |
|---|---|---|---|
| Fair | none | none | All nadir-evaluable anchors; primary |
| Policy-aware | OOF predicted | predicted | Same anchors/seeds/splits as fair; primary |
| Oracle display | observed future | observed future | Common oracle-observable subset; diagnostic only |

Report MAE, RMSE, bias, and paired MAE differences with patient-cluster bootstrap CIs; also give fair/policy results on the oracle subset for a like-for-like oracle display. Replace the absolute 10.5 gate with **paired MAE improvement >=0.5 mmHg versus the retrained fair model and a one-sided 95% patient-cluster bootstrap lower bound >0**. This is ambitious but reachable relative to the 1.43-mmHg oracle gap; it is a forecasting gate, not clinical utility.

## 3) EXP-C: hazard and alert policy

Use landmarking at each pre-onset cuff, with history \(H_t\) containing only information available by \(t\). Let \(T\) be the **first observed** SBP<90 onset. With five-minute future bins \(B_k=(b_{k-1},b_k]\) through 60 minutes, fit discrete hazards
\[
h_k(H_t)=P(T\in t+B_k\mid T>t+b_{k-1},H_t).
\]
Then the deployable timely probability is
\[
p_t=P(15\le T-t\le60\mid T>t,H_t)
=\sum_{k:b_k\in(15,60]}h_k(H_t)\prod_{j<k}[1-h_j(H_t)].
\]
Include 0–15-minute and >60-minute outcomes so early and late events are not mislabeled negatives. Post-onset cuffs leave the risk set; **post-onset is not a competing risk**. Censor at session end/last adequate observation; coverage gaps and imminent windows cannot create negatives. Early termination is potentially informative: use causal-history IPCW and an early-termination competing-risk sensitivity. Repeated landmarks remain clustered by patient in splitting and inference.

The hazard model is independent of alerting. Replay: at each scorable pre-onset cuff, fire if \(p_t\ge\tau\) **and** at least 60 minutes have elapsed since the previous alert; update only that alert’s opening time, never extend/reset it during suppression, and stop at onset/rescue. Do not choose an alert using its eventual position inside the true lead window or an oracle session maximum.

Split folds 0+1 by patient into frozen TUNE/EVAL sets. Select one threshold on TUNE using burden <=0.18 (reserve margin), then evaluate EVAL once. Gate: **timely >=22%, burden <=0.20, plus a paired patient-bootstrap CI for the difference from SBP<90 and a matched-burden sensitivity**. Any further EVAL-driven changes require a new untouched dev split; fold 2 cannot repair overfitting.

## 4) Defensible fold-2 claims

1. “On patient-disjoint fold 2, cross-fitted policy-aware forecasting reduced 60-minute cuff-nadir MAE from \(X\) to \(Y\) mmHg versus an identically trained 59-feature causal GBDT (paired difference \(X-Y\); 95% CI from 2,000 patient-cluster bootstrap resamples).”
2. “Under an identical non-resetting 60-minute replay and a pre-specified non-useful-alert budget of 0.20/session, the hazard policy detected \(X\%\) of first SBP<90 events 15–60 minutes before onset versus \(Y\%\) for current SBP<90 (paired patient-cluster bootstrap 95% CI for timely difference; report burden difference and matched-burden result).”

These are cohort-internal confirmations, not global “best in field,” causal benefit, or external transport claims.

## 5) Main statistical pitfalls and minimum safeguards

- **Immortal time/post-anchor selection:** eligibility must be defined at the anchor; future UF/cuff completeness is outcome availability, never a deployment eligibility condition. Remove actual-end features unconditionally.
- **Informative censoring/early termination:** tabulate censoring by risk and time; use causal-only IPCW and competing-risk sensitivity rather than assuming non-informative censoring.
- **Cuff/machine availability selection:** report included/excluded sessions and availability-stratified results; never classify incompletely observed windows as negative.
- **Pseudo-replication:** patient-disjoint splits and patient-cluster bootstrap for all paired endpoints; do not bootstrap cuffs or sessions independently.
- **Multiplicity:** EXP-B and EXP-C are the only confirmatory families; Holm-adjust their two fold-2 primary tests. Treat EXP-A/D/E and all subgroup results as supportive. Thresholds, seeds, bins, and populations are frozen before EVAL/fold 2.
- **Conformal overclaiming:** calibration must be patient-disjoint and precede the temporal test; marginal 90% coverage does not establish subgroup coverage or safety.

## 6) Highest-value missing experiment

Run a **30-minute no-new-GBDT EXP-C kill test**: on TUNE only, estimate \(P(15\le lead\le60)\) from the existing cuff score, current SBP, and elapsed time using coarse bins or isotonic calibration; replay the single-threshold/non-resetting-refractory policy on EVAL. Compare against SBP<90 at actual and matched burden. If this cannot improve timely detection without exceeding budget, stop the full hazard build and spend remaining compute on EXP-B plus conformal reliability. This directly tests whether timing calibration can unlock the existing ranking before buying another model.