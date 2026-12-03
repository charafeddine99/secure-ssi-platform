"""Offline RBA model comparison on the public synthesized login data set. Research only.

It never connects to the platform, its databases or its live risk decisions; nothing here can block an account.

Data: Wiefling, Jørgensen, Thunem, Lo Iacono (2022), "Login Data Set for Risk-Based Authentication", Zenodo,
doi:10.5281/zenodo.6782156, CC BY 4.0. The values are synthesized ("plausible, but still totally artificial");
the authors say not to use them in productive systems. Paper: ACM TOPS 26(1), 2023, doi:10.1145/3546069.

Usage (repository .venv):  python -I run_experiment.py [--bootstrap 200] [--neg-train 2000000] [--user-fraction 1.0]
Outputs: aggregate results only, in rba_paths.OUT. Cached data and model files stay in rba_paths.WORK.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rba_features as rf  # noqa: E402

from rba_paths import DATA, OUT, WORK  # noqa: E402,F401  (see rba_paths.py)

EXPECTED_MD5 = "cc1b1078b3929650e6c08678caffcc57"
CSV_NAME = "rba-dataset.csv"
SEED = 20261125
USECOLS = [rf.COL_TS, rf.COL_USER, rf.COL_RTT, rf.COL_IP, rf.COL_COUNTRY, rf.COL_REGION, rf.COL_CITY, rf.COL_ASN,
           rf.COL_UA, rf.COL_BROWSER, rf.COL_OS, rf.COL_DEVICE, rf.COL_SUCCESS, rf.COL_ATTACK_IP, rf.COL_ATO]
NUMERIC = {rf.COL_USER: "int64", rf.COL_RTT: "float64", rf.COL_ASN: "float64"}


def log(message: str) -> None:
    print(time.strftime("%H:%M:%S"), message, flush=True)


def md5(path: Path) -> str:
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def load_compact(profile: dict) -> pd.DataFrame:
    cache = WORK / "compact.pkl"
    with zipfile.ZipFile(DATA) as zf, zf.open(CSV_NAME) as handle:
        profile["csv_header"] = handle.readline().decode("utf-8").strip().split(",")
        profile["csv_uncompressed_bytes"] = zf.getinfo(CSV_NAME).file_size
    if cache.exists():
        log("using cached compact frame")
        cached = pd.read_pickle(cache)
        profile.update(json.loads((WORK / "load_profile.json").read_text(encoding="utf-8")))
        return cached
    dtypes = {c: NUMERIC.get(c, "string") for c in USECOLS}
    chunks, missing, rows = [], None, 0
    with zipfile.ZipFile(DATA) as zf, zf.open(CSV_NAME) as handle:
        for i, raw in enumerate(pd.read_csv(handle, usecols=USECOLS, dtype=dtypes, chunksize=2_000_000)):
            counts = raw.isna().sum()
            missing = counts if missing is None else missing + counts
            rows += len(raw)
            chunks.append(rf.compact_chunk(raw))
            if i % 4 == 0:
                log(f"read {rows:,} rows")
    frame = pd.concat(chunks, ignore_index=True)
    del chunks
    load_profile = {"rows": int(rows), "missing_values": {k: int(v) for k, v in missing.items()}}
    profile.update(load_profile)
    WORK.mkdir(parents=True, exist_ok=True)
    frame.to_pickle(cache)
    (WORK / "load_profile.json").write_text(json.dumps(load_profile), encoding="utf-8")
    return frame


def profile_frame(df: pd.DataFrame, profile: dict) -> None:
    ts = pd.to_datetime(df["ts"], unit="ms", utc=True)
    key = pd.util.hash_pandas_object(df[["ts", "user", "ip", "ua", "success", "label"]], index=False)
    ato = df["label"].to_numpy()
    profile.update({
        "time_min_utc": str(ts.min()), "time_max_utc": str(ts.max()),
        "users": int(df["user"].nunique()),
        "successful_logins": int(df["success"].sum()), "failed_logins": int((~df["success"]).sum()),
        "ato_rows": int(ato.sum()),
        "ato_rows_successful": int((ato & df["success"].to_numpy()).sum()),
        "ato_users": int(df.loc[ato, "user"].nunique()),
        "attack_ip_rows": int(df["attack_ip"].sum()),
        "ato_rows_with_attack_ip": int((ato & df["attack_ip"].to_numpy()).sum()),
        "duplicate_rows_same_ts_user_ip_ua_outcome": int(key.duplicated().sum()),
        "ato_by_month": {str(k): int(v) for k, v in ts[ato].dt.strftime("%Y-%m").value_counts().sort_index().items()},
        "rtt_missing_rows": int(df["rtt"].isna().sum()),
    })


def poisson_user_weights(codes: np.ndarray, n_users: int, rng: np.random.Generator) -> np.ndarray:
    return rng.poisson(1.0, size=n_users).astype(np.float64)[codes]


def metrics_at(y: np.ndarray, score: np.ndarray, threshold: float) -> dict:
    pred = score >= threshold
    tp = int((pred & y).sum()); fp = int((pred & ~y).sum()); fn = int((~pred & y).sum()); tn = int((~pred & ~y).sum())
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"threshold": float(threshold), "tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": precision,
            "recall": recall, "f1": f1, "fpr": fp / (fp + tn) if fp + tn else 0.0, "fnr": fn / (fn + tp) if fn + tp else 0.0}


def thresholds_from_validation(y: np.ndarray, score: np.ndarray) -> dict:
    from sklearn.metrics import precision_recall_curve
    negatives = score[~y]
    at_fpr1 = float(np.quantile(negatives, 0.99)) if len(negatives) else float("inf")
    precision, recall, cut = precision_recall_curve(y, score)
    f1 = np.where(precision + recall > 0, 2 * precision * recall / np.maximum(precision + recall, 1e-12), 0)
    best = int(np.argmax(f1[:-1])) if len(cut) else 0
    return {"fpr_1pct": np.nextafter(at_fpr1, np.inf), "max_f1": float(cut[best]) if len(cut) else float("inf")}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--bootstrap", type=int, default=200)
    parser.add_argument("--neg-train", type=int, default=2_000_000)
    parser.add_argument("--user-fraction", type=float, default=1.0)
    parser.add_argument("--drop", default="", help="comma-separated feature names left out (ablation)")
    parser.add_argument("--only", default="", help="comma-separated model names to run besides M0")
    parser.add_argument("--tag", default="", help="suffix for the results file")
    args = parser.parse_args()
    dropped_features = [f for f in args.drop.split(",") if f]
    only_models = {m for m in args.only.split(",") if m}
    unknown = set(dropped_features) - set(rf.ML_FEATURES)
    if unknown:
        raise SystemExit(f"unknown features to drop: {sorted(unknown)}")
    features = [f for f in rf.ML_FEATURES if f not in dropped_features]
    wanted = lambda name: not only_models or name in only_models  # noqa: E731
    import joblib
    import sklearn
    import xgboost as xgb
    from sklearn.ensemble import IsolationForest, RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import average_precision_score, roc_auc_score
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    OUT.mkdir(parents=True, exist_ok=True)
    WORK.mkdir(parents=True, exist_ok=True)
    started = time.time()
    profile: dict = {"data_file": str(DATA), "seed": SEED}
    log("checking the archive MD5")
    profile["md5"] = md5(DATA)
    if profile["md5"] != EXPECTED_MD5:
        raise SystemExit(f"MD5 mismatch: {profile['md5']}")
    df = load_compact(profile)
    if args.user_fraction < 1.0:
        keep_ato = set(df.loc[df["label"], "user"].unique())
        sampled = (pd.util.hash_array(df["user"].to_numpy()) % 10_000) < args.user_fraction * 10_000
        df = df[sampled | df["user"].isin(keep_ato)].reset_index(drop=True)
    profile["user_fraction"] = args.user_fraction
    log("profiling")
    profile_frame(df, profile)
    (OUT / "dataset_profile.json").write_text(json.dumps(profile, indent=2), encoding="utf-8")
    log(f"profile: {profile['rows']:,} rows, {profile['ato_rows']} ATO rows ({profile['ato_rows_successful']} successful)")

    # The "Is Account Takeover" labels stop after November 2020 (none in Dec 2020 - Feb 2021): the labelling window
    # ends there, so later logins cannot be treated as "no attack". Only the labelled window is used, split by
    # calendar month in time order: test = its last 2 months, validation = the 2 months before, train = the rest.
    last_label = pd.to_datetime(int(df.loc[df["label"], "ts"].max()), unit="ms", utc=True)
    label_end = (last_label + pd.offsets.MonthBegin(1)).normalize()
    test_start = label_end - pd.DateOffset(months=2)
    val_start = label_end - pd.DateOffset(months=4)
    to_ms = lambda stamp: int(stamp.value // 1_000_000)  # noqa: E731
    label_end_ms, train_end, val_end = to_ms(label_end), to_ms(val_start), to_ms(test_start)
    dropped_after_labels = int((df["ts"] >= label_end_ms).sum())
    df = df[df["ts"] < label_end_ms].reset_index(drop=True)
    log("causal features")
    df = rf.add_causal_features(df)
    t0, t1 = int(df["ts"].min()), int(df["ts"].max())
    period = np.where(df["ts"] < train_end, 0, np.where(df["ts"] < val_end, 1, 2))
    freqs = rf.global_frequencies(df[period == 0])
    n_users = int(df["user"].nunique())
    total_train_success = int(df.loc[period == 0, "success"].sum())
    successful = df["success"].to_numpy()
    succ = df[successful].copy()
    succ_period = period[successful]
    del df
    succ = rf.add_global_frequency_features(succ, freqs)
    rf.check_no_forbidden_inputs(features)
    X = succ[features].to_numpy(dtype=np.float32)
    y = succ["label"].to_numpy(dtype=bool)
    users = succ["user"].to_numpy()
    split = {name: succ_period == code for code, name in enumerate(["train", "val", "test"])}
    to_iso = lambda ms: str(pd.to_datetime(ms, unit="ms", utc=True))  # noqa: E731
    design = {
        "population": "successful logins (the moment an RBA system scores a correct password)",
        "split": ("time-based by calendar month inside the labelled window (labels stop after Nov 2020): "
                  "train = Feb-Jul 2020, validation = Aug-Sep 2020, test = Oct-Nov 2020; later logins are not used"),
        "boundaries_utc": {"start": to_iso(t0), "train_end": to_iso(train_end), "validation_end": to_iso(val_end),
                           "labelled_window_end": to_iso(label_end_ms), "end_of_used_data": to_iso(t1)},
        "rows_after_labelled_window_not_used": dropped_after_labels,
        "rows": {k: int(v.sum()) for k, v in split.items()},
        "positives": {k: int(y[v].sum()) for k, v in split.items()},
        "users_in_test_also_in_train": int(np.isin(np.unique(users[split["test"]]), np.unique(users[split["train"]])).sum()),
        "features": features,
        "features_dropped_for_ablation": dropped_features,
        "excluded_inputs": sorted(rf.FORBIDDEN_INPUTS),
        "global_frequencies_from": "training-period successful logins only",
    }
    log(f"design: {design['rows']} rows, positives {design['positives']}")
    results: dict = {"design": design, "models": {}, "not_run": {}}

    rng = np.random.default_rng(SEED)
    scores_val, scores_test, chosen = {}, {}, {}
    # M0: Freeman et al. statistical RBA (no training beyond training-period frequencies).
    m0 = rf.freeman_log_score(succ, freqs, n_users=n_users, total_logins=total_train_success)
    scores_val["M0_freeman"], scores_test["M0_freeman"] = m0[split["val"]], m0[split["test"]]
    chosen["M0_freeman"] = {"parameters": "none (formula as reported by Wiefling et al. 2023; no hierarchical smoothing)"}

    # Training sample for supervised models: every positive, plus a random subset of negatives.
    train_idx = np.flatnonzero(split["train"])
    pos_idx = train_idx[y[train_idx]]
    neg_idx = train_idx[~y[train_idx]]
    neg_take = rng.choice(neg_idx, size=min(args.neg_train, len(neg_idx)), replace=False)
    fit_idx = np.concatenate([pos_idx, neg_take])
    Xf, yf = X[fit_idx], y[fit_idx]
    Xv, yv = X[split["val"]], y[split["val"]]
    Xt = X[split["test"]]
    design["supervised_training_rows"] = {"positives": int(len(pos_idx)), "negatives_sampled": int(len(neg_take))}

    def search(name, configs, build, fit, score):
        if yv.sum() == 0:
            raise RuntimeError("validation period has no positive rows; hyperparameters cannot be chosen")
        best = None
        for params in configs:
            model = build(**params)
            fit(model)
            ap = average_precision_score(yv, score(model, Xv))
            log(f"{name} {params} validation PR-AUC {ap:.4f}")
            if best is None or ap > best[0]:
                best = (ap, params, model)
        chosen[name] = {"parameters": best[1], "validation_pr_auc": best[0]}
        scores_val[name], scores_test[name] = score(best[2], Xv), score(best[2], Xt)
        joblib.dump(best[2], WORK / f"{name}.joblib")
        return best[2]

    proba = lambda m, data: m.predict_proba(data)[:, 1]  # noqa: E731
    model_objects = {}
    if len(pos_idx) < 5:
        for name in ("M1_logistic_regression", "M2_random_forest", "M4_xgboost"):
            results["not_run"][name] = f"only {len(pos_idx)} positive rows in the training period"
    else:
        for name in ("M1_logistic_regression", "M2_random_forest", "M3_isolation_forest", "M4_xgboost"):
            if not wanted(name):
                results["not_run"][name] = "not selected for this run (--only)"
        try:
            if not wanted("M1_logistic_regression"):
                raise LookupError("skip")
            model_objects["M1_logistic_regression"] = search(
                "M1_logistic_regression", [{"C": c} for c in (0.01, 0.1, 1.0, 10.0)],
                lambda C: make_pipeline(StandardScaler(), LogisticRegression(C=C, class_weight="balanced", max_iter=2000)),
                lambda m: m.fit(Xf, yf), proba)
        except LookupError:
            pass
        except Exception as error:  # noqa: BLE001
            results["not_run"]["M1_logistic_regression"] = repr(error)
        try:
            if not wanted("M2_random_forest"):
                raise LookupError("skip")
            model_objects["M2_random_forest"] = search(
                "M2_random_forest",
                [{"n_estimators": n, "max_depth": d, "min_samples_leaf": leaf}
                 for n, d, leaf in ((200, 12, 5), (200, None, 20), (300, 20, 10), (100, 8, 1))],
                lambda **p: RandomForestClassifier(**p, class_weight="balanced_subsample", max_samples=500_000,
                                                   n_jobs=-1, random_state=SEED),
                lambda m: m.fit(Xf, yf), proba)
        except LookupError:
            pass
        except Exception as error:  # noqa: BLE001
            results["not_run"]["M2_random_forest"] = repr(error)
        try:
            if not wanted("M4_xgboost"):
                raise LookupError("skip")
            spw = float((~yf).sum()) / max(float(yf.sum()), 1.0)
            model_objects["M4_xgboost"] = search(
                "M4_xgboost",
                [{"max_depth": d, "learning_rate": lr} for d in (3, 5, 7) for lr in (0.05, 0.1)],
                lambda max_depth, learning_rate: xgb.XGBClassifier(
                    n_estimators=600, max_depth=max_depth, learning_rate=learning_rate, subsample=0.8,
                    colsample_bytree=0.8, tree_method="hist", scale_pos_weight=spw, eval_metric="aucpr",
                    early_stopping_rounds=40, n_jobs=8, random_state=SEED),
                lambda m: m.fit(Xf, yf, eval_set=[(Xv, yv)], verbose=False), proba)
        except LookupError:
            pass
        except Exception as error:  # noqa: BLE001
            results["not_run"]["M4_xgboost"] = repr(error)
    try:
        if not wanted("M3_isolation_forest"):
            raise LookupError("skip")
        unlabeled = X[rng.choice(train_idx, size=min(200_000, len(train_idx)), replace=False)]
        model_objects["M3_isolation_forest"] = search(
            "M3_isolation_forest",
            [{"n_estimators": n, "max_samples": s} for n in (100, 300) for s in (256, 4096)],
            lambda n_estimators, max_samples: IsolationForest(
                n_estimators=n_estimators, max_samples=max_samples, n_jobs=-1, random_state=SEED),
            lambda m: m.fit(unlabeled), lambda m, data: -m.score_samples(data))
    except LookupError:
        pass
    except Exception as error:  # noqa: BLE001
        results["not_run"]["M3_isolation_forest"] = repr(error)
    importance = {}
    for name in ("M2_random_forest", "M4_xgboost"):
        model = model_objects.get(name)
        if model is not None:
            ranked = sorted(zip(features, model.feature_importances_.tolist()), key=lambda pair: -pair[1])
            importance[name] = [[feature, round(float(value), 4)] for feature, value in ranked[:10]]
    results["feature_importance_top10"] = importance

    yt = y[split["test"]]
    test_users = users[split["test"]]
    codes, uniques = pd.factorize(test_users)
    boot = {name: {"pr_auc": [], "roc_auc": []} for name in scores_test}
    diffs = {name: [] for name in scores_test if name != "M0_freeman"}
    brng = np.random.default_rng(SEED + 1)
    if yt.sum() > 0 and (~yt).sum() > 0:
        for b in range(args.bootstrap):
            w = poisson_user_weights(codes, len(uniques), brng)
            if (w * yt).sum() == 0:
                continue
            ap = {n: average_precision_score(yt, s, sample_weight=w) for n, s in scores_test.items()}
            for n, s in scores_test.items():
                boot[n]["pr_auc"].append(ap[n])
                boot[n]["roc_auc"].append(roc_auc_score(yt, s, sample_weight=w))
            for n in diffs:
                diffs[n].append(ap[n] - ap["M0_freeman"])
            if b % 50 == 0:
                log(f"bootstrap {b}/{args.bootstrap}")

    ci = lambda v: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] if len(v) >= 20 else None  # noqa: E731
    for name in scores_test:
        thresholds = thresholds_from_validation(y[split["val"]], scores_val[name])
        entry = {
            "chosen": chosen.get(name),
            "test_pr_auc": float(average_precision_score(yt, scores_test[name])) if yt.any() else None,
            "test_roc_auc": float(roc_auc_score(yt, scores_test[name])) if yt.any() and (~yt).any() else None,
            "test_pr_auc_ci95_user_bootstrap": ci(boot[name]["pr_auc"]),
            "test_roc_auc_ci95_user_bootstrap": ci(boot[name]["roc_auc"]),
            "at_validation_fpr_1pct": metrics_at(yt, scores_test[name], thresholds["fpr_1pct"]),
            "at_validation_max_f1": metrics_at(yt, scores_test[name], thresholds["max_f1"]),
            "bootstrap_replicates_used": len(boot[name]["pr_auc"]),
        }
        if name in diffs:
            entry["pr_auc_minus_m0_ci95"] = ci(diffs[name])
        results["models"][name] = entry

    # Detection latency: model scoring time per login on this machine, batch of 100,000 test rows, median of 5.
    sample = np.flatnonzero(split["test"])[:100_000]
    latency = {}
    for name in results["models"]:
        runs = []
        for _ in range(5):
            begin = time.perf_counter()
            if name == "M0_freeman":
                rf.freeman_log_score(succ.iloc[sample], freqs, n_users=n_users, total_logins=total_train_success)
            elif name == "M3_isolation_forest":
                model_objects[name].score_samples(X[sample])
            else:
                model_objects[name].predict_proba(X[sample])
            runs.append((time.perf_counter() - begin) / len(sample))
        latency[name] = float(np.median(runs) * 1e6)
        results["models"][name]["detection_latency_us_per_login"] = latency[name]
    results["detection_latency_definition"] = (
        "model scoring time per login, batch of 100,000 rows, median of 5 runs, on the workstation; "
        "feature lookup of the user's history is not included")
    results["environment"] = {
        "python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__,
        "scikit_learn": sklearn.__version__, "xgboost": xgb.__version__, "platform": platform.platform(),
        "runtime_minutes": round((time.time() - started) / 60, 1), "bootstrap_replicates": args.bootstrap,
        "negatives_sampled_for_training": args.neg_train,
    }
    name = f"results{('_' + args.tag) if args.tag else ''}.json"
    (OUT / name).write_text(json.dumps(results, indent=2, default=float), encoding="utf-8")
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
