# Offline RBA evaluation (research only)

Offline comparison of risk-based authentication (RBA) models on a public, **synthesized** login data set.
Nothing here connects to the platform, its databases or its live risk decisions; no model from this folder
is used by `services/fraud-service`, which stays rule-based (`rule-heuristic-v1`).

## Data

Wiefling, Jørgensen, Thunem, Lo Iacono (2022), *Login Data Set for Risk-Based Authentication*, Zenodo v1.0.0,
doi:10.5281/zenodo.6782156, CC BY 4.0. Paper: ACM TOPS, doi:10.1145/3546069.

The values are synthesized ("plausible, but still totally artificial"); the authors say not to use them in
productive systems. Results here compare models on that data and are **not** evidence of real-world detection.

The data set, its cache and trained model files are never committed. Download `rba-dataset.zip` yourself
(MD5 `cc1b1078b3929650e6c08678caffcc57`, checked on every run) and point the tools at it:

| Variable | Default | Content |
|---|---|---|
| `RBA_DATA_ROOT` | `C:\ssi-research-data` | Base folder for data and cache |
| `RBA_DATASET` | `<RBA_DATA_ROOT>/rba-dataset/rba-dataset.zip` | The downloaded archive |
| `RBA_WORK_DIR` | `<RBA_DATA_ROOT>/rba-work` | Cache and model files |
| `RBA_EVIDENCE_DIR` | `research/security-enhancements/evidence/rba_ml` (local, never committed) | Aggregate result JSON |

Outputs hold aggregate numbers only; no identifiers, IP addresses or user-agent values are written.

## Tools

| File | Purpose |
|---|---|
| `rba_paths.py` | Data, cache and output locations |
| `rba_features.py` | CSV parsing, causal per-user features, Freeman (M0) score, forbidden-input check |
| `run_experiment.py` | Time-split experiment (train Feb–Jul, validate Aug–Sep, test Oct–Nov 2020) |
| `run_user_heldout.py` | User-held-out and campaign-held-out 5-fold evaluation, RTT ablation, user bootstrap |
| `data_quality.py` | Aggregate data-quality profile |
| `report_tables.py`, `summarize*.py` | Markdown tables from the result files |
| `artifact_check.py`, `campaign_check.py`, `feature_importance.py` | Checks for synthesis artefacts, campaign overlap and tree importances |

Models: M0 Freeman statistical RBA, M1 logistic regression, M2 random forest, M3 isolation forest,
M4 XGBoost. Users never cross folds; frequency tables and preprocessing are fitted on training rows only;
hyperparameters, early stopping and thresholds use an inner validation part; test folds are scored once.

## Running

From this folder, with the repository virtual environment (`pip install -r ../../requirements.txt`):

```
python -I -m pytest tests -q
python -I run_user_heldout.py --bootstrap 200 --tag repro
python -I run_user_heldout.py --variants user --no-rtt-variants user --bootstrap 1000 --tag b1000
python -I run_experiment.py --tag repro
python -I run_experiment.py --drop log_rtt,rtt_missing --tag repro_no_rtt
python -I report_tables.py <evidence>/results_user_heldout_repro.json
```

The tests run without the data set. `tests/test_reproduction.py` compares a re-run with earlier saved results and
is skipped when those files are absent. A full user-held-out run takes about 1.5 hours on a laptop.

## Limits

140 account takeovers in 9.84 million successful logins, concentrated in a few networks and countries. Tree
models rank takeovers from campaigns seen in training well, but did not generalize to held-out campaigns. Do not
connect any model from this folder to live authentication or account decisions.
