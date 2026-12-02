# HemoTwin Research Loop — State (ground truth)

Branch: `research` · Started: 2026-12-02 18:45 local · Budget: ≤200 Qoder credits, 5 h.
Rule: every number here is measured on this machine unless marked "documented".

## 0. Mission

Improve models + twin reliability toward research-grade "best in field", without
retreating to "worse but more true". Priority: real, pre-registered gains on
(a) crash/IDH model, (b) nadir forecast, (c) alert utility, (d) causal/interference
honesty, (e) reliability (calibration, transport, uncertainty).

## 1. Asset inventory (this workspace + legacy data workspace)

Legacy raw data workspace: `D:/Project_files/CODE/Hackathon/HemoTwin/HemoTwin - Copy` (4.8 GB).

| Asset | Path | Rows | Notes |
|---|---|---|---|
| Session store (cuffs + machine log) | `artifacts/research/zhang_exam/store_v3.pkl` (320 MB) | 205,482 sessions | per-session `et/es/ed` cuff times/SBP/DBP; machine `mt/muf/mbf/mco/mdt/cum_uf` (muf = UF rate L/h); statics; UF goal |
| Cuff event stream | legacy `artifacts/review_20261107/task00/events_slim.parquet` | 2,342,586 | session_id, t_min, sbp, dbp (+ meta in events_task01) |
| Session table | legacy `artifacts/review_20261107/task01/events_task01.parquet` | 2,342,586 | + uf_goal_L, uf_measured_L, dialysisstart/end, weights |
| History features | legacy `artifacts/review_20261108/hist_features_v3.parquet` | 205,482 | 8 hist + IDWG/IDI/UF history |
| Twin state | legacy `artifacts/cache/twin_state_v1.parquet` | 205,482 | k_pat, beta_pat, n_prior |
| Online cuffs (scorable) | legacy `artifacts/review_20261108/cache/online_cuffs.parquet` | 1,831,345 | t>=30 min, >=2 prior cuffs, label 15–60 |
| Exam features (62) | `artifacts/research/zhang_exam/exam_features.parquet` | 1,831,345 | v3 features at every scorable cuff |
| Per-cuff model scores | legacy `artifacts/review_20261108/cuff_scores.parquet` (90 MB) | 5,494,035 (3 policies) | fold, score_raw/cal, sbp, session_event, event_time_min |
| Forecast anchors | legacy `artifacts/review_20261108/predictions_outer_{v2,v3}.parquet` | 38,143 | fold 0/1/2, observed_nadir/30/60, pred_gbdt (+v3 9.28–9.56 MAE) |
| Future-UF oracle | legacy `artifacts/review_20261107/task01/anchors_base.pkl` | 38k anchors | per-anchor 1-min future UF vector |
| Frozen event frames | legacy `artifacts/cache/{tr,va,te}_fvv3.parquet` | 1.08M | patient-disjoint v3 exam (0.9228 AUROC) |
| Frozen split manifest | src/splits.py seed 20261107, 3 outer folds | patient-level | fold 0/1 = dev, fold 2 = confirm |

Compute: 8 cores CPU, 16 GB-class RAM, GTX 1650 4 GB (torch not installed — GBDT/statistics path).

## 2. Documented baselines (pre-existing, not re-measured yet here)

- Event model v3 (62 feat, 3-seed LGBM + isotonic): own exam AUROC **0.9228** (patient-disjoint, 15–60 min, te 169,854); Zhang exam 0.951 session-random / 0.950 patient-random.
- Forecast fair pre-anchor (59 feat): fold-2 **MAE 10.9855**, bias −2.417, RMSE 14.652.
- Forecast oracle display (72 feat, observed future UF): fold-2 MAE **9.6008** (v2) / **9.5568** (v3 file, measured now).
- Alert: current-SBP<90 rule 20.2% timely @ 0.171 burden (dev); adopted alert-v1 rule fold-2 14.1% @ 0.26; model score channel closed.
- G7 UF step-down causal experiment: FAIL, +0.13 mmHg per 0.25 L/h cut [−2.63, +3.06].
- Twin-v3b patient-relative alerts: no grid point under 0.25 burden.
- Spanish external frame AUROC 0.474 (label semantics differ) — external transport failed.

## 3. Findings from today's audit (measured 2026-12-02)

### 3.1 Nurse interference is real and large (store sample, 8,000 random sessions)

- 84.7% of sessions have ≥1 UF-rate change (incl. pauses); excluding last 10 min, **0.86 sustained cuts/session**; 41% of cuts are full pauses; median cut size 0.42 L/h.
- UF shortfall vs goal: mean 8.6% of prescribed UF, median 3.8%, p90 44.9%.
- **Controller signal:** P(cut in next 15 min | SBP) = **22.0%** if SBP≤90, 13.4% (90–95), 11.8% (95–100), 8.5% (105–110), 7.1% (110–120), 3.9% (>130) → 5.6× gradient. P(cut in 30 min) = 10.6% overall.
- 24.6% of cuts follow an ≥8 mmHg SBP drop within the previous ~2 cuffs.
- Implication A: future UF is predictable from causal state → a policy-aware forecast is possible.
- Implication B: the "future-UF oracle" feature block is post-treatment and partly encodes future SBP → the 9.60 oracle MAE is an optimistic, not a legitimate, target. G7's null is explained by confounding-by-indication (cuts are triggered by falling SBP).
- Implication C: GBDT fair model already partially learns the average feedback; gains must come from explicitly modelling the controller.

### 3.2 Leakage audit (duration-derived features)

- `minutes_to_end`, `elapsed_frac`, `uf_required_Lh`, `uf_gap_Lh` use the *actual* session end (early termination is itself an outcome). Univariate AUC vs label on te_fvv3: 0.529/0.517/0.539/0.583 — small individually, interaction untested. Must ablate (EXP-E).

### 3.3 Forecast fold MAE (measured now, predictions_outer_v3.parquet)

- pred_gbdt MAE: fold 0 9.4968, fold 1 9.2816, fold 2 9.5568 (oracle-style 72 feat).

## 4. Hypotheses / bottleneck ranking

- H1 (user's): nurse UF interference breaks causal/counterfactual claims and caps forecasting. → CONFIRMED in data (§3.1); model-side attack: policy-aware UF forecast + controller-aware twin.
- H2: alert utility is policy-limited, not ranking-limited (AUROC .92 but 14–20% timely). → hazard/time-to-event policy that fires once inside the 15–60 min lead window should dominate threshold rules.
- H3: forecast accuracy gap to oracle (10.99 → 9.56) is partly recoverable by predicting future UF (policy model), legitimately.
- H4: reliability gaps: no temporal transport test, no conformal intervals, calibration drift unknown.
- H5: single-cohort evidence — cheapest external-ish test = temporal split (train ≤2016, test ≥2017/18).

## 5. Pre-registered experiment plan (dev = folds 0+1; fold 2 touched ONCE per segment)

| ID | Segment | Intervention | Primary gate (dev) | Confirm |
|---|---|---|---|---|
| EXP-A | nurse audit | taper/cut detection + controller hazard curves | descriptive; no gate | n/a |
| EXP-B | policy-aware forecast | UF-policy model predicts 13 future-UF features from 59 causal → nadir model on (59+13 predicted) | MAE < 10.5 (vs fair 10.99) | fold 2 one-shot |
| EXP-C | alert utility | lead-time-aware hazard model; fire once inside lead 15–60; budget ≤0.20 | timely ≥ 22% @ burden ≤0.20 (beat SBP rule 20.2% @ 0.171) | fold 2 one-shot |
| EXP-D | reliability | temporal validation (train ≤2016 → test later); quantile + conformal nadir bands | coverage 90±2% nominal; AUROC drift <0.02 | n/a |
| EXP-E | leakage | retrain without actual-end features; replace with planned-duration versions | ΔAUROC < 0.01 → keep removal | fold 2 |

Success = at least one of EXP-B/EXP-C beats its gate on fold-2 confirm with clustered bootstrap CI, and EXP-D/E close the honesty gaps without losing headline performance.

## 6. Running log

- 18:45 audit start. Branch clean except untracked `research/`, `scripts/research/`.
- 19:05 inventory complete; baselines recorded.
- 19:10 nurse-interference quantification done (§3.1). Leakage probe done (§3.2).
- 19:21 Kimi review 1 (`research/kimi_review_1.md`): freeze fold 2; EXP-E mandatory;
  EXP-C gate = timely ≥22% @ burden ≤0.20 + matched-burden comparator; paired
  patient-cluster bootstrap; EXP-B gate = paired ΔMAE ≥0.5 with CI hi<0.
- 19:30 loop1 data build (`scripts/research/loop1_build.py` → `artifacts/research/loop1/`):
  1.83M cuff hazard table (fold/role, lead labels, nurse cut features) + 38,143
  anchor forecast table (59 causal + 13 oracle UF). Fold mapping verified 0
  mismatches vs frozen cuff_scores.
- 19:55 alert hazard v1 run: harness bug (refractory state not reset per
  session) produced 2-3 fires; run discarded as invalid, no conclusions used.
- 20:10 alert hazard v2 (fixed): 2 LGBM models (timely 15-60 hazard AUC 0.9245,
  early >60 hazard AUC 0.8852) on 58 clean + 3 nurse features.
  TUNE grid → selected p_timely≥0.389 (lam 0). **EVAL read 1** 13.44% timely @
  0.129 burden. **Fold-2 one-shot** 15.90% timely @ 0.155 (useful 21.3%);
  rescue-98.88 comparator 14.12% @ 0.123. Gate (22% @0.20) **FAILED**.
- 20:20 alert diagnostics (TUNE): of 2,383 event sessions — 36.4% have no cuff
  in the 15-60 min window (hard ceiling), 25.4% timely, 31.6% missed (no fire
  before onset despite window cuff), 2.6% early-blocked, 3.9% late-only.
  Event sessions with a window cuff have mean SBP 115 at window, 127 pre.
- 20:45 **guard result (fold 2, exact reproduction of alert-v1):** SBP<98.88 +
  refractory without guard = 14.12% timely @ 0.2608 burden — bit-identical to
  the documented alert-v1 confirm. Adding the prior-onset guard (suppress after
  any observed SBP<90): same 14.12% timely, burden **0.1227** (−53%). Also
  SBP<96.5: 11.29% @ 0.089 (guard) vs 0.227 (no guard).
- 21:00 EXP-B forecast (pre-registered): fair 59-feat fold-2 MAE **10.087**;
  policy-aware 59+12 predicted UF MAE **10.052** (Δ −0.035 [−0.066,−0.004]);
  oracle 72-feat MAE **9.565**. Policy captures only 7% of the oracle gap →
  the future-UF advantage is mostly idiosyncratic nurse behaviour, not a
  learnable policy. Gate (Δ≥0.5) **FAILED**. Note: the documented fair 10.9855
  was a fold-0-only model; dev-trained (0+1) fair already reaches 10.09.
- 21:15 forecast tuning (dev TUNE only, EVAL top-2, one fold-2 confirm):
  base59 10.087 → all-causal-extras + tuned HP (lr .03, leaves 63, ff .75)
  fold-2 MAE **10.0105**, bias −0.036; Δ vs base59 −0.077 [−0.125,−0.030].
  MAE-objective variant: fold-2 MAE 9.929 but bias −0.75 (over-prediction) —
  reported as variant, not adopted (bias risk for the <90 projection logic).
  **Headline: −0.97 mmHg (−8.8%) vs the shipped fair forecast (10.9855),
  fully causal, internal fold-2 confirm.**

- 21:30 matched-budget alert analysis (TUNE selection at the shipped rule's own
  0.26 budget): hazard TUNE 24.0% @0.255 → EVAL 17.5% @0.192 → **fold-2 20.35%
  timely (27.3% useful) @0.221**; matched SBP<101.5+guard rule fold-2 18.8%
  @0.180. Hazard − rescue = +1.5pp [−0.5, +4.0] → **null: the ML hazard adds
  nothing over a re-tuned SBP threshold at matched burden.** The deployable
  alert gain is the guard + threshold re-tune: **14.1% @0.26 shipped →
  18.8% @0.18** (+4.7pp timely, −31% burden), no ML model needed.
- 21:35 event audit (running): v3_62 strict-label fold-2 AUROC 0.9558
  [0.9484,0.9614], ECE 0.0030 (n 275,861; label_cov, our 3-fold split — not
  comparable to the documented 0.9228 exam).

- 22:20 event audit final: leakage 62→58 = 0.9558→0.9421 (−0.0137); clean 60
  with prior-session duration proxies = **0.9493** [0.9413,0.9556], ECE 0.0054
  → honest shippable event feature set. Temporal leave-one-year-out (58):
  2013 0.9419 / 2014 0.9421 / 2015 0.9483 / 2016 0.9486 / 2017 0.9519 /
  2018 0.9569 — no era degradation. hist_dur_mean10 verified strictly prior
  (1,070/1,070 first sessions NaN).
- 22:40 decision-threshold truth: documented forecast recall90 0.526 belongs
  to the oracle-assisted model (our oracle recall90 0.529 @ false90 0.033);
  fair/tuned causal models get 0.437/0.436 @ false90 0.031. The oracle
  advantage is concentrated in the crash tail — future UF is informative
  mainly when the nurse reacts during a crash.
- 22:50 paired patient-cluster bootstrap (fold 2, 2,000 resamples,
  Bonferroni 97.5%): guard vs shipped Δtimely 0, Δburden −0.139
  [−0.188,−0.098]; guard+SBP<101.5 vs shipped Δtimely **+4.71pp
  [+3.84,+5.53]**, Δburden **−0.082 [−0.124,−0.045]** → statistically
  dominates the shipped alert rule on both endpoints.
- 23:00 Kimi review 2 (`research/kimi_review_2.md`): event model = clean_60
  (prior-session proxies); tuned forecast = post-hoc reused-benchmark
  candidate, not independent confirmation; alert = policy correction led by
  the deterministic guard; hazard null framed as operational finding.
- 23:08 forecast temporal validation (independent of fold 2): train <2017 ->
  test 2017+ MAE **9.574** (bias +0.22, n 10,050); train <2018 -> test 2018
  MAE **9.795** (bias +0.73, n 3,227). Recipe transports across eras with a
  pessimistic (safe-direction) bias.
- Report: `research/loop1_report.md` (with provenance/multiple-read table).
- Commits on `research`: `9ccbd1f` (loop 1), `997840b` (temporal validation;
  this commit also accidentally truncated state.md, restored here).

## 7. Verdict

Real, reproducible gains: (1) alert policy statistically dominates the
shipped rule (+4.7pp timely, −31% burden, CIs exclude 0) via a deterministic
guard + threshold re-tune; (2) honest event model at 0.9493 fold-2 with
leakage removed and temporal transport shown; (3) forecast at 10.01 mmHg
(fold 2) — −8.8% vs shipped — as a disclosed post-hoc candidate. Clean nulls:
policy-aware UF and ML hazard add nothing at matched burden; the future-UF
oracle is post-treatment and its advantage is unlearnable. Next loop should
re-validate the tuned forecast on an untouched split and re-run G7 as a
stratified (SBP-zone) estimand rather than marginal.

## 8. README update (2026-12-03)

Applied the trustable audit corrections to the research-branch README:
leakage footnote on the 0.923 (0.9228 -> 0.9157 on the exact frozen exam),
post-treatment caveat on the 9.60 oracle display, G7 mechanism sentence,
exact fold-2 alarm numbers plus the guard/re-tune research findings (labelled
not shipped), fold-2 re-use disclosure, fluid-arithmetic wording fix, and the
research report link. Shipped-model numbers left unchanged (10.99, 0.923,
8.2%). verify_claim_boundary.py: 14/14 PASS.

## 9. Zhang exam, leakage-free (2026-12-03)

Re-ran Zhang's exam on HEMOBP with the frozen splits (seed 20261202):
v3 62 features reproduces 0.9510 (session-random) / 0.9504 (patient-random),
exactly the documented numbers. Dropping the four actual-session-end features:
**0.9379 [0.9318, 0.9436] / 0.9366 [0.9240, 0.9454]**; AUPRC 0.485/0.430;
per-reading sens @90% spec 0.798/0.800; session sens @78% spec 0.944/0.959.
Vs Zhang 2023 (US): +0.051 / +0.061 AUROC and 94.4% vs 73.4% session
sensitivity at matched specificity — matched protocol, different cohort.
README rewritten in plain English with this comparison and the audit results;
verify_claim_boundary.py 14/14 PASS.
