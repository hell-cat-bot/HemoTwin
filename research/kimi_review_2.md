# HemoTwin results review 2

## 1) Defensible claims and required softening

None supports a literal “best in field” claim without a defined external comparator; these are **cohort-internal, patient-disjoint** results. The strongest claims are:

1. **Leakage-resistant event prediction:** “On held-out fold 2 (275,861 strict-coverage anchors; 11.0% prevalence), the clean model using 58 causal features plus two strictly prior-session duration proxies achieved AUROC **0.9493** (95% CI **0.9413–0.9556**) and ECE **0.0054**. Removing four actual-session-end features reduced AUROC from 0.9558 to 0.9421; historical duration proxies recovered 0.0072 AUROC without current-session future information.” This is the strongest prediction claim, assuming patient-clustered CIs and training-only preprocessing.
2. **Alert-policy correction:** “Under exact fold-2 Task02 replay, a prior-onset guard preserved timely detection at **14.12%** while reducing non-useful burden from **0.2608 to 0.1227 episodes/session (−53.0%)**. The TUNE-selected guard + SBP<101.5 policy achieved **18.82% timely at 0.1795 burden**, numerically dominating the shipped rule on both endpoints.” Add paired patient-level CIs before calling statistical dominance.
3. **Forecasting is a negative/near-null primary result, not a breakthrough:** the pre-registered policy-aware model improved MAE by only **0.035 mmHg** (95% CI 0.004–0.066) and **failed its 0.5-mmHg gate**. The tuned causal candidate’s 10.0105 MAE and 0.077-mmHg improvement are promising but exploratory.

Soften or exclude as performance claims: oracle MAE 9.5648 and recall90 0.529 are **post-treatment, non-deployable diagnostics**; documented recall 0.526 must be relabeled oracle-assisted. The hazard model did not demonstrate matched-burden benefit (+1.53 pp, CI −0.50 to +3.96) and exceeded the original 0.20 burden cap. Conformal intervals have marginal coverage only; crash-session coverage of 76.9% on fold 2 precludes a general “reliable uncertainty” claim.

## 2) Honest presentation of repeated fold-2 reads

Use a provenance table with model, features, training/tuning data, chronological run order, pre-registration status, and every fold-2 access. Make the **pre-registered fair/policy/oracle comparison the primary forecast analysis** and state plainly that its gate failed. Report the fair retrain as the reference for that comparison; do not attribute its improvement over the shipped 10.9855 solely to modeling because training folds and early stopping also changed.

Label the tuned fully causal model and MAE-objective variant **post-hoc candidates developed after fold-2 inspection**. Their fold-2 numbers are reused-benchmark, model-selection estimates—not independent confirmation; CIs describe sampling variability but do not restore confirmatory error control. Disclose the 9.929 variant and why it was rejected (bias −0.75), rather than hiding it. Retain all candidate results in a supplement and state that the tuned candidate requires a new temporal or otherwise untouched validation before headline adoption. This preserves the result while accurately downgrading its evidentiary status.

## 3) Which event model is honest?

**Yes: clean_60 is the preferred operational model, clean_58 is the leakage-ablation reference, and v3_62 is a contaminated diagnostic—not a deployable headline.** Rename “planned-duration” to **prior-session historical-duration proxy** unless an actual plan was recorded at the anchor.

Remaining checks are essential:

- Each historical duration value must use only sessions strictly before the current session; first-ever sessions require NaN/missing indicators, not current-session or full-cohort imputation.
- All history, twin state, preprocessing, feature selection, and isotonic calibration must be fit within training data only.
- Verify that no other feature uses actual current-session end, future UF, future cuff density, or post-onset rows.
- Strict-coverage labeling still selects on future observation and session length: this is selection/spectrum bias even without feature leakage. Report inclusion flow and patient-clustered inference.
- Temporal results remain necessary for transport; fold-2 AUROC/ECE alone do not establish it.

## 4) Make alerts a policy contribution

Lead with the **deterministic correctness fix**: alerts after an observed onset cannot be timely, and removing them halved burden without sacrificing detection. Then present the TUNE-selected simple threshold as the preferred lightweight operating point if its fold-2 evaluation was frozen before viewing results.

Frame the hazard result as an operational finding: excellent ranking AUCs did **not** translate into statistically demonstrated matched-burden utility, so added ML complexity is not justified. The ceiling analysis strengthens this contribution by separating measurement limitations (36.4% of event sessions lack a scorable cuff in the 15–60-minute window) from policy misses (31.6%). The conclusion is “fix replay semantics, adopt the simpler policy, and prioritize measurement coverage,” not “hazard modeling succeeded.”

## 5) Single highest-value <=20-minute analysis

Run a **paired patient-cluster bootstrap (2,000 resamples) of the existing fold-2 alert replay outputs**. For guard versus shipped and guard+101.5 versus shipped, report 95% CIs for timely-detection and burden differences on identical patients/sessions; Holm-adjust the two comparisons. This directly tests the strongest operational claim, preserves pairing and within-patient clustering, and requires no new model or data. If both timely improvement and burden reduction exclude zero for guard+101.5, “statistically dominates the shipped rule” becomes defensible; otherwise retain “numerically dominates.”