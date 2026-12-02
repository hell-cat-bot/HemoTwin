# HemoTwin vs Zhang et al. (NDT 2023): the same exam, on our cohort

**Date:** 2026-12-02 · **Branch:** `research` · **Status:** retrospective, single-cohort, research prototype — not a medical device.

## TL;DR

- The ~0.89 AUROC comparator is **Zhang et al., _Nephrol Dial Transplant_ 2023**
  (PMID 37055366, doi:10.1093/ndt/gfad070). **It did not use HEMOBP** — the
  cohort is US (Fresenius Medical Care / Renal Research Institute), 693
  patients, 42,656 sessions.
- The actual HEMOBP-based 2025 paper (Huang et al., _Clin Kidney J_ 2025,
  PMID 41424729) is an **SBP-regression** study (MAE 10.57–11.33 mmHg), not an
  AUROC-0.89 predictor. So the paper our model compares against is Zhang.
- We rebuilt the HemoTwin v3 pipeline (62 features, 3-seed LightGBM + isotonic —
  the model family behind our 0.923) and retrained it under **Zhang's exam
  conditions** on HEMOBP.
- Result: **AUROC 0.951** (session-random 80/20) and **0.950**
  (patient-random 80/20), vs Zhang's **0.887 / 0.876**. At matching
  ~78% session specificity, session sensitivity is **93.0% vs 73.4%**.
- **Honest reading:** same exam design, **different cohort**. This is
  "upper range on a like-for-like protocol", not a cross-cohort win.
- Harness validity: re-running **our own original 15–60 min exam** with the
  same rebuilt feature pipeline gives **AUROC 0.9220** vs the documented
  **0.9228** (Δ −0.0008). The retraining harness is sound.

## 1. The paper and its exam

Zhang H, Wang LC, Chaudhuri S, et al. *Real-time prediction of intradialytic
hypotension using machine learning and cloud computing infrastructure.*
Nephrol Dial Transplant. 2023;38(7):1761–1769.

| Item | Zhang et al. |
|---|---|
| Cohort | US, Fresenius/RRI cloud data; 693 patients, 42,656 sessions, 355,693 SBP measurements |
| IDH definition | SBP < 90 mmHg |
| Unit of prediction | every intradialytic SBP measurement |
| Horizon | IDH in the next **15–75 min** |
| Split A (headline) | sessions randomly split 80/20 (train 34,124 / test 8,532 sessions) |
| Split B (sensitivity) | patients randomly split 80/20 (554 train / 139 test patients) |
| AUROC (A / B) | **0.887** [0.881–0.892] / **0.876** [0.870–0.882] |
| AUPRC (A) | 0.334 |
| Per-measurement operating point | sensitivity **0.65** at specificity 0.90 |
| Session-level operating point | sensitivity **0.734** at specificity 0.780 |
| IDH session rate | 16.2% |

## 2. What we ran (the same exam on HEMOBP)

**Data.** HEMOBP (Lin et al., Sci Data 2019; CC BY 4.0): 1,070 patients,
205,482 quality-eligible sessions, 2,342,586 cuff events.
**1,831,345 scorable cuffs** (≥30 min into session, ≥2 prior cuffs).

**Model.** HemoTwin v3 pipeline — the one that produced the 0.923 crash score:
62 causal features (BP trajectory, UF/machine channels, static EHR, patient
history, twin state), 3-seed LightGBM (num_leaves 31, lr 0.02, early stopping),
isotonic calibration. Train negatives capped at 6/session (training only; test
kept at natural prevalence). This is a **retrain of the same recipe**, not the
frozen artifact, because the artifact's legacy feature store is not shipped.
The recipe is validated below by re-running our own exam.

**Labels (SBP<90 in (t+15, t+75]).**

| Variant | Definition | Anchors | Prevalence |
|---|---|---|---|
| `label_paper` (headline) | every scorable cuff labelled from recorded follow-up, no censoring (the way the paper's recorded-data pipeline behaves) | 1,831,345 | 4.80% |
| `label_cov` (strict) | negative requires the session observed past t+75; anchors without follow-up are censored, never labelled 0 | 845,805 (46.2% of cuffs) | 10.40% |

**Splits.** Random **80/20 by session** (headline) and random **80/20 by
patient** (sensitivity). Training pool split 80/10/10 into fit / early-stop /
calibration; test set untouched. Split seed 20261202.

**Metrics.** AUROC (patient-clustered bootstrap, 200 resamples), AUPRC,
sensitivity at 90% anchor specificity, session-level sensitivity at ~78%
session specificity (specificity-matched to Zhang; their 0.09 probability
threshold is not portable to our calibrated scale), ECE.

## 3. Results

### 3.1 Zhang's exam applied to HEMOBP

| Exam | Test set | Prevalence | AUROC [95% CI] | AUPRC | Sens @ 90% anchor spec | Session sens @ ~78% spec | ECE |
|---|---|---|---|---|---|---|---|
| **Session-random, paper-style label** | 366,501 cuffs / 41,096 sessions | 4.93% | **0.9510** [0.9456–0.9560] | 0.5420 | 0.847 | **0.930** @ 0.781 | 0.0019 |
| **Patient-random, paper-style label** | 362,247 cuffs / 40,702 sessions | 4.72% | **0.9504** [0.9401–0.9571] | 0.4943 | 0.857 | **0.929** @ 0.780 | 0.0041 |
| Session-random, strict coverage label | 168,608 cuffs | 10.25% | **0.9613** [0.9568–0.9654] | 0.8291 | 0.879 | **0.963** @ 0.781 | 0.0027 |

Session-level AUROC (max cuff score vs session had IDH): 0.933 (session split),
0.929 (patient split), 0.971 (strict). Test-split IDH session rate: 10.1–10.5%
(vs Zhang 16.2%).

### 3.2 Side-by-side with the paper

| Metric | Zhang 2023 (US) | HemoTwin v3 recipe (HEMOBP) |
|---|---|---|
| AUROC, session-random 80/20 | 0.887 [0.881–0.892] | **0.9510** [0.9456–0.9560] |
| AUROC, patient-random 80/20 | 0.876 [0.870–0.882] | **0.9504** [0.9401–0.9571] |
| AUPRC (session split) | 0.334 | 0.5420 |
| Sensitivity @ 90% anchor specificity | 0.65 | 0.847 |
| Session sensitivity @ 78% specificity | 0.734 | 0.930 |
| IDH session rate | 16.2% | 10.5% |

### 3.3 Harness sanity check (our original exam, rebuilt features)

| Metric | Documented v3 artifact | Rebuilt-feature retrain |
|---|---|---|
| Exam | patient-disjoint 70/15/15, first onset in (t+15, t+60] | same anchors/labels/split, rebuilt features |
| AUROC | **0.9228** [0.9055–0.9373] | **0.9220** [0.9022–0.9369] |
| AUPRC | 0.2496 | 0.2590 |
| Sens @ 90% spec | 0.7206 | 0.7281 |
| Test anchors | 169,854 | 166,715 (98.2% feature-matched) |

Δ AUROC = **−0.0008**. The pipeline reproduces the documented result.

## 4. How to read this comparison

**Same exam design, different cohort.** Label, horizon, scoring unit, split
structure and metrics match Zhang. The patients, machine fleet, era, treatment
practice and case mix do not (IDH sessions 10.5% vs 16.2%; Taiwan vs US).
A cross-cohort "we beat them" is not supported.

**Anchor eligibility differs slightly.** Zhang scored measurements "whenever
SBP was measured"; we score cuffs after minute 30 with ≥2 prior cuffs (so the
causal history features exist). The paper-style label covers all 1.83M scorable
cuffs; the strict variant shows the result is not an artifact of label
censoring (0.951 → 0.961).

**Patient split barely moves the score** (0.951 → 0.950) while Zhang's moved
0.887 → 0.876. Same-patient sessions in the session split can help via patient
history; that history is causal (earlier sessions only), and the patient-split
result shows the signal is not patient memorisation.

**AUPRC is prevalence-sensitive.** Our 0.542 comes with a 4.9% anchor
prevalence; Zhang's 0.334 with a higher IDH session rate. AUROC and the
specificity-matched session comparison are the portable numbers.

**Both evaluations are single-cohort internal.** Neither our result nor
Zhang's is externally validated. No alert-utility, treatment-effect or
clinical-benefit claim is made. Our online alarm test remains 8.2% timely
detection; the model is a shadow display.

## 5. Verdict

On Zhang's exam design applied to HEMOBP, the HemoTwin v3 pipeline reaches
**AUROC 0.951 (session-random)** and **0.950 (patient-random)**, versus
Zhang's **0.887 / 0.876** on their US cohort, with **93.0% vs 73.4%** session
sensitivity at matched ~78% specificity. This is **upper range on a
like-for-like protocol** — evidence that our ranking signal is not an artifact
of our easier 15–60 min horizon — but it is **not** a cross-cohort victory.
A true head-to-head needs Zhang's data or an external cohort.

## 6. Reproduce

```bash
# branch: research
python scripts/research/zhang_exam.py --stage all       # features + all protocols
python scripts/research/zhang_exam.py --stage train     # reuse cached features
```

Artifacts (gitignored): `artifacts/research/zhang_exam/` —
`store_v3.pkl`, `exam_features.parquet`, `results.json`, `results_*.json`,
models. Total runtime: **20m 32s** feature build + **22m 42s** training/eval.

Inputs reused from the v1 research workspace (`HemoTwin - Copy`): raw HEMOBP
CSVs, `online_cuffs.parquet`, `events_slim.parquet`, `hist_features_v3.parquet`,
`twin_state_v1.parquet`, and the frozen v3 exam frames `tr/va/te_fvv3.parquet`
(for the sanity check).
