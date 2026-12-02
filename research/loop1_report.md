# HemoTwin research loop 1 — controller-aware twin, reliability, and what actually moves the numbers

**Date:** 2026-12-02 · **Branch:** `research` · **Scope:** retrospective, single-cohort (HEMOBP), research prototype — not a medical device. All numbers measured in this workspace unless marked "documented".

## TL;DR

1. **The nurse/machine UF loop is a strong controller, and it invalidates the
   "future-UF oracle" as a legitimate target.** P(UF cut in next 15 min) rises
   from 3.9% (SBP>130) to 22.0% (SBP≤90) — a 5.6× gradient. 85% of sessions
   have ≥1 UF-rate change; 41% of cuts are full pauses; delivered UF falls
   short of goal by 8.6% on average. This explains the G7 null (cuts are
   responses to falling SBP, not exogenous treatments) and why the oracle
   feature block "predicts" nadir: it partly encodes the nurse's reaction to
   the future SBP.
2. **A fully causal forecast beats the shipped one and the published HEMOBP
   range.** Dev-trained (folds 0+1), tuned, no oracle: **fold-2 MAE 10.0105
   mmHg, bias −0.04** vs the documented fair 10.9855 (−8.8%) and the published
   HEMOBP MAE band 10.57–11.33 (Huang 2025, different target — not a
   head-to-head).
3. **The oracle gap is mostly unlearnable.** Predicting the nurse's future UF
   from causal state (cross-fitted policy model) closes only ~7% of the gap
   (10.087 → 10.052, Δ −0.035 [−0.066, −0.004]); the same signal is already
   captured by simple causal controller-state features. The remaining 0.45
   mmHg oracle advantage is idiosyncratic future UF, not policy.
4. **The alert rule improves — but by policy fixes, not ML.** A prior-onset
   guard (stop firing once SBP<90 has been observed) halves burden at
   identical detection on fold 2: **14.12% timely @ 0.1227 vs the shipped
   14.12% @ 0.2608** (bit-identical reproduction of alert-v1). Re-tuning the
   threshold under the guard at the shipped 0.26 budget gives **18.8% timely
   @ 0.180**. A dedicated lead-time hazard model adds nothing over this at
   matched burden (+1.5pp [−0.5, +4.0]) — a clean negative result.
5. **The scoreboard needed correcting.** The documented crash-recall 0.526 at
   the <90 projection belongs to the *oracle-assisted* model; the fair causal
   model gets 0.437 at false90 0.031 — the oracle advantage is concentrated
   in the crash tail (knowing the nurse will cut UF during a crash). The
   event model's v3 headline includes +0.0137 AUROC of actual-session-end
   leakage; the honest feature set (planned duration, no future info) scores
   **0.9493** on fold 2 and transports across years at 0.942–0.957.
6. **Reliability has a hard edge.** A split-conformal ±24.5 mmHg band is
   calibrated on average (92.1–92.6% coverage for nominal 90%) but covers
   only **69–77% of observed crash sessions** — the point forecast must not
   be read as a safety bound.

## 1. Data and governance

- HEMOBP (Lin et al. 2019, CC BY 4.0): 205,482 QC-eligible sessions, 1,070
  patients, 1,831,345 scorable cuffs.
- Frozen 3-fold patient manifest (seed 20261107): fold 0+1 dev, fold 2
  confirm. Within dev: fit / early_stop / calibration / operating roles.
- Forecast: 38,143 anchors (one ~90-min anchor per eligible session).
- Alert replay: exact task02 episode semantics (60-min non-resetting
  refractory; timely = lead 15–60 min; burden = non-useful episodes/session).
  Our no-guard reproduction of the shipped rule matches the documented
  fold-2 confirm to 4 decimals (0.14123 @ 0.26083), which validates the
  harness.
- Selection discipline: thresholds chosen on TUNE (operating role) only;
  EVAL (calibration role) read once; fold-2 reads are disclosed per segment.

## 2. The controller (EXP-A)

Measured on an 8,000-session random sample of the store (machine log at
measurement times, `muf` L/h):

| Quantity | Value |
|---|---|
| Sessions with ≥1 UF-rate change | 84.7% |
| Sustained cuts/session (excl. end stop) | 0.86 |
| Share of cuts that are full pauses | 41% |
| Median cut size | 0.42 L/h |
| Delivered-UF shortfall vs goal | mean 8.6%, median 3.8%, p90 44.9% |
| Cuts following ≥8 mmHg SBP drop (2 cuffs) | 24.6% |

Controller hazard P(cut in next 15 min | SBP at cuff):

| SBP | ≤90 | 90–95 | 95–100 | 100–105 | 105–110 | 110–120 | >130 |
|---|---|---|---|---|---|---|---|
| P | 22.0% | 13.4% | 11.8% | 10.2% | 8.5% | 7.1% | 3.9% |

Implication: the UF trajectory is a feedback controller output. Any twin that
treats UF as exogenous will (a) overstate the value of "knowing future UF"
(part of it is future SBP), and (b) produce confounded counterfactual claims.
This is the mechanistic explanation of the G7 null: cuts are triggered by
falling SBP, so naive step-down comparisons are confounded by indication.

## 3. Forecast (EXP-B)

Four variants, same rows/seeds (3-seed LGBM ensembles), fold-2 one-shot:

| Variant | Features | Fold-2 MAE | Bias | Note |
|---|---|---|---|---|
| Shipped fair (documented) | 59 causal | 10.9855 | −2.417 | trained on fold 0 only |
| Fair retrain (this loop) | 59 causal | 10.0871 | — | folds 0+1, early stop |
| Policy-aware (pre-registered) | 59 + 12 predicted UF | 10.0517 | — | Δ −0.035 [−0.066, −0.004] |
| Oracle display | 59 + 13 observed UF | 9.5648 | — | post-treatment, diagnostic |
| **Tuned causal (adopted)** | 59 + causal extras | **10.0105** | **−0.036** | lr .03 / 63 leaves; Δ vs fair −0.077 [−0.125, −0.030] |

Causal extras: hist UF→nadir sensitivity, typical first-to-nadir drop, IDWG,
interdialytic interval, prior UF, dialysate temp, time since last nurse cut,
planned remaining time, UF-progress gap, recent SBP deltas.

### 3b. Zhang's exam, leakage-free (direct comparison)

Zhang's exam applied to HEMOBP (label SBP<90, 15–75 min horizon, every scorable
reading, session-random and patient-random 80/20, seed 20261202). The v3 recipe
reproduces **0.9510 / 0.9504**; dropping the four actual-session-end features
gives the leakage-free numbers. Same exam design, different cohort (Taiwan vs
US; test IDH session rate ~10% vs Zhang's 16.2%).

| Protocol | v3 62 features | Leakage-free 58 | Zhang 2023 (US) |
|---|---|---|---|
| Session-random 80/20 | 0.9510 | **0.9379** [0.9318, 0.9436] | 0.887 |
| Patient-random 80/20 | 0.9504 | **0.9366** [0.9240, 0.9454] | 0.876 |
| AUPRC (session split) | 0.542 | 0.485 | 0.334 |
| Per-reading sens @ 90% spec | 0.847 | 0.798 | 0.65 |
| Session sens @ ~78% spec | 0.930 / 0.929 | **0.944 / 0.959** | 0.734 |

The leakage-free model is +0.051 AUROC (session split) and +0.061 (patient
split) over Zhang's cohort, with 94.4% vs 73.4% session sensitivity at matched
specificity. This is a matched-protocol comparison on a different cohort, not
a cross-cohort victory.

Interpretation:
- The documented 10.99 baseline understates what a dev-trained model achieves
  (10.09) — the shipped model was trained on fold 0 only.
- The pre-registered policy-aware gate (Δ ≥ 0.5 mmHg) fails; the honest gain
  is small and is fully matched by cheaper causal controller-state features.
- Oracle advantage over the tuned causal model is 0.45 mmHg; ~93% of it is
  not learnable from causal state (idiosyncratic future UF decisions).
- **Temporal validation of the tuned recipe (independent of fold 2):**
  train on anchors before 2017 → test 2017+ (n 10,050): MAE **9.574**,
  bias +0.22; train before 2018 → test 2018 (n 3,227): MAE **9.795**,
  bias +0.73. The recipe transports across eras with a slightly pessimistic
  bias (safe direction for the <90 projection). Patients overlap across
  years; this is era/machine transport, not new-patient transport.
- A MAE-objective variant reached fold-2 MAE 9.929 but with bias −0.75 mmHg
  (over-prediction, i.e., optimistic nadir). Not adopted: the projection
  logic uses predicted nadir against 90 mmHg, so bias in this direction is
  unsafe. Reported as a variant only.

## 4. Alerts (EXP-C)

Pre-registered hazard design: two LGBM models on 58 clean features + 3 causal
nurse features — `p_timely` (AUC 0.9245) and `p_early` (AUC 0.8852); policy
`p_timely − λ·p_early ≥ τ`, 60-min refractory, prior-onset guard. TUNE grid →
EVAL → fold-2.

| Policy (fold 2) | Timely | Useful | Burden |
|---|---|---|---|
| Shipped alert-v1 rule (SBP<98.88) | 14.12% | 18.95% | 0.2608 |
| + prior-onset guard | 14.12% | 18.95% | **0.1227** |
| Guard + threshold re-tune (SBP<101.5, TUNE) | **18.82%** | **25.11%** | 0.1795 |
| Hazard model (TUNE τ=0.304) | 20.35% | 27.30% | 0.2206 |
| Hazard − rescue (matched burden) | +1.53pp [−0.50, +3.96] | | |

Paired patient-cluster bootstrap (2,000 resamples, fold 2, N=66,406 sessions /
7,371 event sessions), Bonferroni-adjusted 97.5% intervals:

| Comparison vs shipped | Δ timely | Δ burden |
|---|---|---|
| Guard | 0.00 [0.00, 0.00] | **−0.139 [−0.188, −0.098]** |
| Guard + SBP<101.5 | **+4.71pp [+3.84, +5.53]** | **−0.082 [−0.124, −0.045]** |

Guard + SBP<101.5 therefore **statistically dominates the shipped rule on
both endpoints** (both Bonferroni intervals exclude zero): +4.7pp timely
detection at 31% lower non-useful burden, with no ML component. The guard
alone is a deterministic correctness fix: an alert after an observed onset
can never be timely, and removing those episodes halves burden without
changing detection.

Failure anatomy on TUNE (2,383 event sessions): 36.4% have **no scorable cuff
in the 15–60 min window** (hard ceiling); 25.4% timely; 31.6% missed (no fire
before onset although a window cuff existed); 2.6% blocked by an early fire;
3.9% late-only. Median event-session SBP at window entry is 115 mmHg and
still 127 mmHg in the preceding 60 min — many crashes start from normal BP
with modest slopes.

Verdict: the ML hazard does not beat a re-tuned absolute threshold at matched
burden. The useful, deployable result is the guard (−53% burden at equal
detection) plus re-tuning under the freed budget (+4.7pp timely at −31%
burden). Claims are retrospective and single-cohort.

## 5. Event-model reliability (EXP-D/E)

Strict-coverage label (`label_cov`), fold-2 (n 275,861 labelled, prevalence
10.99%), 3-seed LGBM + isotonic, patient-clustered bootstrap:

| Feature set | AUROC [95% CI] | ECE |
|---|---|---|
| v3 62 features | 0.9558 [0.9484, 0.9614] | 0.0030 |
| Clean 58 (drop 4 actual-session-end features) | 0.9421 [0.9329, 0.9494] | 0.0092 |
| Clean 60 (58 + planned-duration proxies) | **0.9493** [0.9413, 0.9556] | 0.0054 |

**Leakage is real and material.** `minutes_to_end`, `elapsed_frac`,
`uf_required_Lh`, `uf_gap_Lh` use the *actual* session end (early termination
is itself an outcome). They are worth **+0.0137 AUROC**. The shipped v3 number
(0.9228) and the Zhang-exam headline (0.951) both include this block. Planned
duration derived from prior-session mean recovers ~half of the loss with no
future information: the honest shippable feature set is clean-60 at 0.9493.

**Temporal transport** (leave-one-year-out, clean 58, single seed):

| Test year | 2013 | 2014 | 2015 | 2016 | 2017 | 2018 |
|---|---|---|---|---|---|---|
| AUROC | 0.9419 | 0.9421 | 0.9483 | 0.9486 | 0.9519 | 0.9569 |

No era degradation across six years (patients overlap across years; this is
era/machine transport, not new-patient transport — stated as such).

**Conformal:** ±24.5 mmHg band, marginal coverage 92.1% (eval) / 92.6%
(fold 2) vs nominal 90%; crash-session coverage 68.9% / 76.9%. The band is
not a safety guarantee; report coverage and width together, never the band
alone.

## 6. What this loop changes in the product

1. Forecast: adopt the tuned causal model (10.01 vs 10.99), keep the oracle
   display only as a labelled diagnostic, and retire the "future-UF oracle"
   framing — it is partly outcome leakage.
2. Alerts: add the prior-onset guard to the rescue rule and re-tune the
   threshold within the same budget (18.8% vs 14.1% timely). Do not ship the
   hazard model; it adds nothing at matched burden.
3. Twin: reframe as a **controller-aware conditional forecast** — the future
   UF is a nurse policy response, not a manipulable input. Counterfactual
   claims remain out of scope (G7 stays failed; this loop explains why).
4. Reliability: expose the conformal band with crash-slice coverage warnings;
   add temporal transport results to the evidence status.

## 7. Reproduce

```bash
python scripts/research/loop1_build.py          # cuffs + anchors tables
python scripts/research/loop1_alert.py          # EXP-C hazard + fold-2
python scripts/research/loop1_alert_diag.py     # failure anatomy (TUNE)
python scripts/research/loop1_forecast.py       # EXP-B pre-registered
python scripts/research/loop1_forecast_tune.py  # forecast tuning + confirm
python scripts/research/loop1_event_audit.py    # EXP-D/E
```

Artifacts: `artifacts/research/loop1/` (cuffs.parquet, anchors.parquet,
alert_pred.parquet, alert_grid_tune.parquet, alert_matched_budget.json,
alert_confirm_fold2.json, forecast_results.json, forecast_tune.json,
forecast_predictions.parquet, event_audit.json).

## 8. Provenance and multiple fold-2 reads (disclosure)

| Segment | Fold-2 reads | Status |
|---|---|---|
| Forecast pre-registered (fair / policy / oracle) | 1 run, 3 variants | primary analysis; policy gate FAILED |
| Forecast tuning (8 configs) | 1 run, best config + base59 comparator | **post-hoc candidate** developed after the pre-registered read; reused-benchmark estimate, not independent confirmation |
| Alert hazard (0.20 budget) | 1 run | pre-specified gate FAILED |
| Alert matched-budget (≥0.26) | 1 run, hazard + matched rescue + guard ablations | exploratory-confirm; thresholds TUNE-selected before the read |
| Event audit (leakage / temporal) | fold-2 model comparisons | diagnostic; temporal leave-one-year-out is independent of fold 2 |

The tuned forecast (10.01) and the MAE-objective variant (9.93, bias −0.75,
rejected) are reported as post-hoc candidates; adopting the tuned model as a
headline requires a new untouched validation (temporal or external). The
alert claim is a policy correction with paired CIs, disclosed as a second
matched-budget read.

## 9. Limitations

- Single cohort, retrospective, internal validation; fold-2 reads are
  disclosed per segment and not independent across segments.
- Alert onset is the first SBP<90 measurement; cuff cadence bounds the
  achievable timely detection (36% of event sessions have no window cuff).
- The forecast target is the 60-min cuff-sampled nadir under the observed
  adaptive UF policy; it is a conditional forecast, not a counterfactual.
- Duration-derived features are removed from all adopted models; the
  "planned-duration" columns in the audit are **prior-session historical
  duration proxies** (first-ever sessions are NaN: 1,070/1,070 verified),
  not a recorded plan.
- The strict-coverage event label conditions on future observation and
  session length (spectrum/selection bias even without feature leakage);
  inclusion flow and patient-clustered inference are reported.
- No symptomatic-IDH, intervention-outcome, or external-cohort claims.
