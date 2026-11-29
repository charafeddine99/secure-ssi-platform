"""User-held-out and campaign-held-out evaluation of the offline RBA models. Research only.

It never connects to the platform, its databases or its live risk decisions; nothing here can block an account.

Why: the main experiment (run_experiment.py) splits by time only. Users appear in both training and test, and
16 of the 22 test account takeovers came from networks (ASNs) that already had takeovers in training. Its result
can therefore reflect recognising one persistent campaign rather than generalising. Here:

- users never cross folds (k-fold cross-validation over users; groups never span folds);
- in the campaign variants, takeover victims whose takeover logins share a network (ASN) or a country are one
  group, so a test fold's attack networks or countries never appear among the training takeovers;
- in the "user_time" variant, users are disjoint AND time is held out: training-fold users' Feb-Jul logins train,
  their Aug-Sep logins validate, and the test-fold users' Oct-Nov logins are scored. Pooled over the folds this
  scores exactly the 22 takeovers of the main experiment's test period, with no user overlap.

Unchanged from the main experiment: population (successful logins), labelled window (Feb-Nov 2020), causal
per-user features (a login sees only the same user's earlier logins, so features carry nothing across users),
forbidden inputs (user id, attack-IP flag, label, success flag, timestamp).

Rebuilt in every fold from training-fold users only: the global frequency features and the Freeman (M0)
population terms. Model selection, XGBoost early stopping and thresholds use an inner validation part of the
training folds; a test fold is scored once. Pooled out-of-fold scores give PR-AUC and ROC-AUC with a
user-cluster Poisson bootstrap; thresholded counts are summed over folds.

Usage (repository .venv):
  python -I run_user_heldout.py [--variants user,user_time,campaign_asn,campaign_country] [--no-rtt-variants user]
                                [--folds 5] [--bootstrap 200] [--neg-train 1000000] [--user-fraction 1.0] [--tag x]
Outputs: aggregate results only, <rba_paths.OUT>/results_user_heldout{_tag}.json (rewritten after every
variant, so a stopped run keeps what finished).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import platform
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rba_features as rf  # noqa: E402
from run_experiment import (  # noqa: E402
    DATA, EXPECTED_MD5, OUT, SEED, load_compact, log, md5, metrics_at,
)

RTT_FEATURES = ("log_rtt", "rtt_missing")
FREQ_FEATURES = ("asn", "country", "browser", "os", "device")
VARIANTS = ("user", "user_time", "campaign_asn", "campaign_country")
M2_CONFIGS = ((200, 20, 10), (200, None, 20))
M4_CONFIGS = ((5, 0.05), (7, 0.1))
M1_CONFIGS = (0.01, 1.0)
M3_CONFIG = {"n_estimators": 100, "max_samples": 4096}
INNER_VAL_NEGATIVES = 500_000


# ----------------------------------------------------------------------------------------------- splitting
def campaign_groups(pos_users: np.ndarray, pos_keys: np.ndarray) -> dict[int, str]:
    """Connected components linking takeover victims whose takeover logins share a key (ASN or country)."""
    parent: dict[str, str] = {}

    def find(node: str) -> str:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for user, key in zip(pos_users.tolist(), pos_keys.tolist()):
        a, b = find(f"u:{user}"), find(f"k:{key}")
        if a != b:
            parent[a] = b
    return {user: find(f"u:{user}") for user in set(pos_users.tolist())}


def stratified_group_folds(row_users: np.ndarray, row_labels: np.ndarray, k: int, seed: int,
                           groups: dict[int, str] | None = None) -> np.ndarray:
    """Fold index per row. A user (and a whole group of positive users) is always in exactly one fold.

    Users with a positive row are spread so that folds get similar numbers of positive rows (largest group first,
    ties in random order). All other users are dealt round-robin in a seeded random order.
    """
    uniq, inverse = np.unique(row_users, return_inverse=True)
    positives = np.bincount(inverse, weights=row_labels.astype(np.float64), minlength=len(uniq))
    fold_of_user = np.empty(len(uniq), dtype=np.int16)
    rng = np.random.default_rng(seed)
    negative_users = np.flatnonzero(positives == 0)
    fold_of_user[negative_users[rng.permutation(len(negative_users))]] = np.arange(len(negative_users)) % k
    members: dict[str, list[int]] = {}
    for index in np.flatnonzero(positives > 0).tolist():
        user = int(uniq[index])
        key = groups.get(user, f"u:{user}") if groups else f"u:{user}"
        members.setdefault(key, []).append(index)
    ordered = list(members.values())
    rng.shuffle(ordered)
    ordered.sort(key=lambda group: -float(positives[group].sum()))  # stable: shuffled order among equals
    load = np.zeros(k)
    for group in ordered:
        fold = int(np.argmin(load))
        fold_of_user[group] = fold
        load[fold] += float(positives[group].sum())
    return fold_of_user[inverse].astype(np.int16)


def pick_inner_validation(inner_fold: np.ndarray, labels: np.ndarray, k: int) -> int:
    """The inner fold whose positive count is closest to an even share (and not zero)."""
    load = np.bincount(inner_fold, weights=labels.astype(np.float64), minlength=k)
    target = load.sum() / k
    candidates = [f for f in range(k) if load[f] > 0] or list(range(k))
    return int(min(candidates, key=lambda f: (abs(load[f] - target), f)))


# ------------------------------------------------------------------------------------------------- metrics
def sorted_view(score: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    order = np.argsort(-score, kind="mergesort")
    s = score[order]
    last = np.ones(len(s), dtype=bool)
    if len(s) > 1:
        last[:-1] = s[1:] != s[:-1]
    return order, last


def weighted_ap_auc(y_sorted: np.ndarray, w_sorted: np.ndarray, last: np.ndarray) -> tuple[float, float]:
    """Average precision and ROC-AUC with sample weights, as scikit-learn defines them, from pre-sorted scores."""
    wp = w_sorted * y_sorted
    tp = np.cumsum(wp)[last]
    fp = np.cumsum(w_sorted - wp)[last]
    if len(tp) == 0 or tp[-1] <= 0 or fp[-1] <= 0:
        return float("nan"), float("nan")
    called = tp + fp
    precision = np.divide(tp, called, out=np.zeros_like(tp), where=called > 0)
    recall = tp / tp[-1]
    ap = float(np.sum(np.diff(np.concatenate(([0.0], recall))) * precision))
    fpr = np.concatenate(([0.0], fp / fp[-1]))
    tpr = np.concatenate(([0.0], recall))
    auc = float(np.sum(np.diff(fpr) * (tpr[1:] + tpr[:-1]) / 2.0))
    return ap, auc


def weighted_thresholds(y: np.ndarray, score: np.ndarray, weight: np.ndarray) -> dict[str, float]:
    """Thresholds chosen on validation: 1 % false-positive rate among negatives, and the best F1."""
    negatives, neg_w = score[~y], weight[~y]
    if len(negatives) == 0:
        return {"fpr_1pct": float("inf"), "max_f1": float("inf")}
    order = np.argsort(negatives)
    cum = np.cumsum(neg_w[order]) / neg_w.sum()
    at_fpr1 = float(negatives[order][min(np.searchsorted(cum, 0.99), len(order) - 1)])
    order_all, last = sorted_view(score)
    ys, ws, ss = y[order_all].astype(np.float64), weight[order_all], score[order_all]
    tp = np.cumsum(ws * ys)[last]
    fp = np.cumsum(ws * (1 - ys))[last]
    cuts = ss[last]
    if tp[-1] <= 0:
        return {"fpr_1pct": float(np.nextafter(at_fpr1, np.inf)), "max_f1": float("inf")}
    precision = np.divide(tp, tp + fp, out=np.zeros_like(tp), where=(tp + fp) > 0)
    recall = tp / tp[-1]
    f1 = np.divide(2 * precision * recall, precision + recall, out=np.zeros_like(tp), where=(precision + recall) > 0)
    return {"fpr_1pct": float(np.nextafter(at_fpr1, np.inf)), "max_f1": float(cuts[int(np.argmax(f1))])}


def add_counts(total: dict, part: dict) -> dict:
    for key in ("tp", "fp", "fn", "tn"):
        total[key] = total.get(key, 0) + part[key]
    return total


def finish_counts(c: dict) -> dict:
    tp, fp, fn, tn = c.get("tp", 0), c.get("fp", 0), c.get("fn", 0), c.get("tn", 0)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "tn": tn, "precision": precision, "recall": recall,
            "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
            "fpr": fp / (fp + tn) if fp + tn else 0.0, "fnr": fn / (fn + tp) if fn + tp else 0.0}


# ------------------------------------------------------------------------------------------------ features
def frequency_tables(succ: pd.DataFrame, mask: np.ndarray) -> tuple[dict[str, tuple[pd.Series, int]], int]:
    """Value counts over the given (training) successful logins only."""
    part = succ.loc[mask]
    total = max(int(len(part)), 1)
    names = sorted(set(FREQ_FEATURES) | set(rf.FREEMAN_FEATURES))
    return {name: (part[name].value_counts(), total) for name in names}, total


def build_matrix(succ: pd.DataFrame, rows: np.ndarray, freqs: dict, features: list[str]) -> np.ndarray:
    out = np.empty((len(rows), len(features)), dtype=np.float32)
    part = succ.iloc[rows]
    for j, name in enumerate(features):
        if name.startswith("logfreq_"):
            counts, total = freqs[name.removeprefix("logfreq_")]
            mapped = part[name.removeprefix("logfreq_")].map(counts).fillna(0).to_numpy(dtype=np.float64)
            out[:, j] = np.log((mapped + 1.0) / (total + 1.0))
        else:
            out[:, j] = part[name].to_numpy(dtype=np.float32)
    return out


def set_low_priority() -> None:
    """Leave the machine responsive while the long run works in the background (Windows only)."""
    if sys.platform == "win32":
        kernel32 = ctypes.windll.kernel32
        # The pseudo-handle is pointer-sized; without these types it is truncated and the call fails silently.
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        kernel32.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), 0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS


# ------------------------------------------------------------------------------------------------- one fold
def run_fold(succ, period, fold, f, variant, groups, features, args, rng, threads):
    import xgboost as xgb
    from sklearn.ensemble import IsolationForest, RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    y_all = succ["label"].to_numpy(dtype=bool)
    users = succ["user"].to_numpy()
    if variant == "user_time":
        train_rows = np.flatnonzero((fold != f) & (period == 0))
        val_rows = np.flatnonzero((fold != f) & (period == 1))
        test_rows = np.flatnonzero((fold == f) & (period == 2))
    else:
        train_pool = np.flatnonzero(fold != f)
        test_rows = np.flatnonzero(fold == f)
        inner = stratified_group_folds(users[train_pool], y_all[train_pool], args.folds, SEED + 100 + f, groups)
        chosen_inner = pick_inner_validation(inner, y_all[train_pool], args.folds)
        val_rows = train_pool[inner == chosen_inner]
        train_rows = train_pool[inner != chosen_inner]
    train_users = np.unique(users[train_rows])
    val_users = np.unique(users[val_rows])
    test_users = np.unique(users[test_rows])
    overlap = int(np.isin(test_users, train_users).sum() + np.isin(test_users, val_users).sum())
    if overlap:
        raise RuntimeError(f"fold {f}: {overlap} test users also in training/validation")
    stats = {
        "fold": f,
        "train": {"rows": int(len(train_rows)), "users": int(len(train_users)),
                  "positives": int(y_all[train_rows].sum()), "negatives": int((~y_all[train_rows]).sum()),
                  "ato_users": int(len(np.unique(users[train_rows][y_all[train_rows]])))},
        "validation": {"rows": int(len(val_rows)), "users": int(len(val_users)),
                       "positives": int(y_all[val_rows].sum()), "negatives": int((~y_all[val_rows]).sum()),
                       "ato_users": int(len(np.unique(users[val_rows][y_all[val_rows]])))},
        "test": {"rows": int(len(test_rows)), "users": int(len(test_users)),
                 "positives": int(y_all[test_rows].sum()), "negatives": int((~y_all[test_rows]).sum()),
                 "ato_users": int(len(np.unique(users[test_rows][y_all[test_rows]])))},
        "user_overlap_test_vs_train_or_validation": overlap,
    }
    fit_side = np.concatenate([train_rows, val_rows])
    for key in ("asn", "country"):
        train_keys = set(succ[key].to_numpy()[fit_side][y_all[fit_side]].tolist())
        test_keys = set(succ[key].to_numpy()[test_rows][y_all[test_rows]].tolist())
        stats[f"ato_{key}_shared_by_test_and_training_takeovers"] = len(train_keys & test_keys)
    if variant == "campaign_asn" and stats["ato_asn_shared_by_test_and_training_takeovers"]:
        raise RuntimeError(f"fold {f}: attack networks cross folds")
    if variant == "campaign_country" and stats["ato_country_shared_by_test_and_training_takeovers"]:
        raise RuntimeError(f"fold {f}: attack countries cross folds")

    train_mask = np.zeros(len(succ), dtype=bool)
    train_mask[train_rows] = True
    freqs, total_train = frequency_tables(succ, train_mask)
    stats["frequency_tables_from"] = "training rows of this fold only"
    y_tr, y_val, y_te = y_all[train_rows], y_all[val_rows], y_all[test_rows]

    # Inner validation for selection and thresholds: all positives, a weighted sample of the negatives.
    val_neg = np.flatnonzero(~y_val)
    keep_neg = rng.choice(val_neg, size=min(INNER_VAL_NEGATIVES, len(val_neg)), replace=False)
    val_pick = np.sort(np.concatenate([np.flatnonzero(y_val), keep_neg]))
    val_weight = np.where(y_val[val_pick], 1.0, len(val_neg) / max(len(keep_neg), 1))
    val_sel = val_rows[val_pick]
    yv = y_all[val_sel]

    X_val = build_matrix(succ, val_sel, freqs, features)
    X_test = build_matrix(succ, test_rows, freqs, features)
    n_users_total = int(succ["user"].nunique())

    def freeman(rows):
        return rf.freeman_log_score(succ.iloc[rows], freqs, n_users=n_users_total, total_logins=total_train)

    scores_val, scores_test, chosen, not_run = {}, {}, {}, {}
    scores_val["M0_freeman"] = freeman(val_sel)
    started_scoring = time.perf_counter()
    scores_test["M0_freeman"] = freeman(test_rows)
    chosen["M0_freeman"] = {"parameters": "none (no training)", "fit_seconds": 0.0,
                            "score_microseconds_per_login": _per_login(started_scoring, len(test_rows))}

    pos_idx = train_rows[y_tr]
    neg_idx = train_rows[~y_tr]
    neg_take = rng.choice(neg_idx, size=min(args.neg_train, len(neg_idx)), replace=False)
    fit_rows = np.concatenate([pos_idx, neg_take])
    X_fit = build_matrix(succ, fit_rows, freqs, features)
    y_fit = y_all[fit_rows]
    stats["supervised_training_sample"] = {"positives": int(len(pos_idx)), "negatives_sampled": int(len(neg_take))}

    def select(name, candidates):
        best = None
        for label, make in candidates:
            started_fit = time.perf_counter()
            model = make()
            fit_seconds = time.perf_counter() - started_fit
            ap, _ = weighted_ap_auc(*_view(yv, model_score(model, X_val), val_weight))
            log(f"  {variant} fold {f} {name} {label} inner-validation PR-AUC {ap:.4f}")
            if best is None or ap > best[0]:
                best = (ap, label, model, fit_seconds)
        scores_val[name] = model_score(best[2], X_val)
        started_scoring = time.perf_counter()
        scores_test[name] = model_score(best[2], X_test)
        chosen[name] = {"parameters": best[1], "inner_validation_pr_auc": best[0],
                        "fit_seconds": round(best[3], 2),
                        "score_microseconds_per_login": _per_login(started_scoring, len(test_rows))}
        importances = getattr(best[2], "feature_importances_", None)
        if importances is not None:
            stats.setdefault("feature_importance", {})[name] = dict(zip(features, map(float, importances)))
        return best[2]

    def model_score(model, X):
        if isinstance(model, IsolationForest):
            return -model.score_samples(X)
        return model.predict_proba(X)[:, 1]

    if len(pos_idx) < 5 or yv.sum() == 0:
        for name in ("M1_logistic_regression", "M2_random_forest", "M4_xgboost"):
            not_run[name] = f"{len(pos_idx)} training positives, {int(yv.sum())} validation positives"
    else:
        select("M1_logistic_regression", [
            (f"C={c}", lambda c=c: make_pipeline(StandardScaler(), LogisticRegression(
                C=c, class_weight="balanced", max_iter=2000)).fit(X_fit, y_fit)) for c in M1_CONFIGS])
        select("M2_random_forest", [
            (f"{n} trees, depth {d}, leaf {leaf}", lambda n=n, d=d, leaf=leaf: RandomForestClassifier(
                n_estimators=n, max_depth=d, min_samples_leaf=leaf, class_weight="balanced_subsample",
                max_samples=min(500_000, len(fit_rows)), n_jobs=threads, random_state=SEED).fit(X_fit, y_fit))
            for n, d, leaf in M2_CONFIGS])
        spw = float((~y_fit).sum()) / max(float(y_fit.sum()), 1.0)
        select("M4_xgboost", [
            (f"depth {d}, learning rate {lr}", lambda d=d, lr=lr: xgb.XGBClassifier(
                n_estimators=600, max_depth=d, learning_rate=lr, subsample=0.8, colsample_bytree=0.8,
                tree_method="hist", scale_pos_weight=spw, eval_metric="aucpr", early_stopping_rounds=40,
                n_jobs=threads, random_state=SEED).fit(X_fit, y_fit, eval_set=[(X_val, yv)], sample_weight_eval_set=[val_weight],
                                                       verbose=False))
            for d, lr in M4_CONFIGS])
    unlabeled = build_matrix(succ, rng.choice(train_rows, size=min(200_000, len(train_rows)), replace=False), freqs, features)
    select("M3_isolation_forest", [(f"{M3_CONFIG['n_estimators']} trees, max_samples {M3_CONFIG['max_samples']}",
                                    lambda: IsolationForest(**M3_CONFIG, n_jobs=threads, random_state=SEED).fit(unlabeled))])

    thresholded = {}
    for name in scores_test:
        cuts = weighted_thresholds(yv, scores_val[name], val_weight)
        thresholded[name] = {key: metrics_at(y_te, scores_test[name], cut) for key, cut in
                             (("at_validation_fpr_1pct", cuts["fpr_1pct"]), ("at_validation_max_f1", cuts["max_f1"]))}
        # Which test takeovers each validation-chosen threshold catches (for the month and campaign breakdowns).
        thresholded[name]["positive_flags"] = {key: (scores_test[name][y_te] >= cut) for key, cut in
                                               (("at_validation_fpr_1pct", cuts["fpr_1pct"]),
                                                ("at_validation_max_f1", cuts["max_f1"]))}
        ap, auc = weighted_ap_auc(*_view(y_te, scores_test[name], np.ones(len(y_te))))
        thresholded[name]["fold_test_pr_auc"], thresholded[name]["fold_test_roc_auc"] = ap, auc
    return stats, test_rows, scores_test, chosen, not_run, thresholded


def user_bootstrap_weights(codes: np.ndarray, n_users: int, rng: np.random.Generator) -> np.ndarray:
    """Poisson(1) bootstrap over users: every login of a user gets that user's weight (cluster bootstrap)."""
    return rng.poisson(1.0, size=n_users).astype(np.float64)[codes]


def _per_login(started: float, rows: int) -> float:
    return round((time.perf_counter() - started) / max(rows, 1) * 1e6, 3)


def breakdown(keys: np.ndarray, flags: np.ndarray) -> dict[str, dict[str, int]]:
    """Takeovers and how many of them a threshold caught, per key (test month or attack campaign)."""
    out: dict[str, dict[str, int]] = {}
    for key, flag in zip(keys.tolist(), flags.tolist()):
        entry = out.setdefault(str(key), {"takeovers": 0, "caught": 0})
        entry["takeovers"] += 1
        entry["caught"] += int(flag)
    return dict(sorted(out.items()))


def _view(y, score, weight):
    order, last = sorted_view(score)
    return y[order].astype(np.float64), weight[order], last


# ---------------------------------------------------------------------------------------------- one variant
def run_variant(succ, period, variant, drop_rtt, args, threads):
    y_all = succ["label"].to_numpy(dtype=bool)
    users = succ["user"].to_numpy()
    features = [f for f in rf.ML_FEATURES if not (drop_rtt and f in RTT_FEATURES)]
    rf.check_no_forbidden_inputs(features)
    groups = None
    if variant in ("campaign_asn", "campaign_country"):
        key = "asn" if variant == "campaign_asn" else "country"
        groups = campaign_groups(users[y_all], succ[key].to_numpy()[y_all])
    fold = stratified_group_folds(users, y_all, args.folds, SEED, groups)
    rng = np.random.default_rng(SEED + 7)
    pooled_rows, pooled_scores, pooled_flags = [], {}, {}
    fold_stats, per_fold, thresholded_total, complete = [], [], {}, {}
    for f in range(args.folds):
        started = time.time()
        stats, test_rows, scores_test, chosen, not_run, thresholded = run_fold(
            succ, period, fold, f, variant, groups, features, args, rng, threads)
        stats["minutes"] = round((time.time() - started) / 60, 1)
        stats["chosen"] = chosen
        stats["not_run"] = not_run
        fold_stats.append(stats)
        pooled_rows.append(test_rows)
        for name, score in scores_test.items():
            pooled_scores.setdefault(name, []).append(score)
            for key, flags in thresholded[name].pop("positive_flags").items():
                pooled_flags.setdefault(name, {}).setdefault(key, []).append(flags)
            thresholded_total.setdefault(name, {"at_validation_fpr_1pct": {}, "at_validation_max_f1": {}})
            for key in ("at_validation_fpr_1pct", "at_validation_max_f1"):
                add_counts(thresholded_total[name][key], thresholded[name][key])
        per_fold.append({name: {"pr_auc": t["fold_test_pr_auc"], "roc_auc": t["fold_test_roc_auc"]}
                         for name, t in thresholded.items()})
        log(f"{variant}{' no-RTT' if drop_rtt else ''} fold {f} done in {stats['minutes']} min: "
            f"test {stats['test']['positives']} positives / {stats['test']['rows']:,} rows")
    rows = np.concatenate(pooled_rows)
    y = y_all[rows]
    positive_rows = rows[y]
    months = pd.to_datetime(succ["ts"].to_numpy()[positive_rows], unit="ms", utc=True).strftime("%Y-%m").to_numpy()
    asn_campaign = campaign_groups(users[y_all], succ["asn"].to_numpy()[y_all])
    campaigns = np.array([asn_campaign[u] for u in users[positive_rows].tolist()], dtype=object)
    campaign_names = {key: f"C{i + 1:02d}" for i, key in enumerate(sorted(set(campaigns.tolist()),
                      key=lambda k: (-int((campaigns == k).sum()), k)))}
    campaigns = np.array([campaign_names[c] for c in campaigns.tolist()], dtype=object)
    test_users = users[rows]
    codes, uniques = pd.factorize(test_users)
    complete = {name: len(parts) == args.folds for name, parts in pooled_scores.items()}
    views = {}
    for name, parts in pooled_scores.items():
        if complete[name]:
            order, last = sorted_view(np.concatenate(parts))
            views[name] = (order, last, y[order].astype(np.float64))
    models = {}
    for name, (order, last, y_sorted) in views.items():
        ap, auc = weighted_ap_auc(y_sorted, np.ones(len(y)), last)
        models[name] = {"pooled_test_pr_auc": ap, "pooled_test_roc_auc": auc}
    boot = {name: {"pr_auc": [], "roc_auc": []} for name in views}
    diffs = {name: [] for name in views if name != "M0_freeman"}
    brng = np.random.default_rng(SEED + 1)
    for b in range(args.bootstrap):
        w = user_bootstrap_weights(codes, len(uniques), brng)
        if (w * y).sum() == 0:
            continue
        values = {}
        for name, (order, last, y_sorted) in views.items():
            values[name] = weighted_ap_auc(y_sorted, w[order], last)
            boot[name]["pr_auc"].append(values[name][0])
            boot[name]["roc_auc"].append(values[name][1])
        if "M0_freeman" in values:
            for name in diffs:
                diffs[name].append(values[name][0] - values["M0_freeman"][0])
        if b % 50 == 0:
            log(f"  bootstrap {b}/{args.bootstrap}")
    ci = lambda v: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))] if len(v) >= 20 else None  # noqa: E731
    for name in views:
        models[name].update({
            "pooled_test_pr_auc_ci95_user_bootstrap": ci(boot[name]["pr_auc"]),
            "pooled_test_roc_auc_ci95_user_bootstrap": ci(boot[name]["roc_auc"]),
            "pr_auc_minus_m0_ci95": ci(diffs[name]) if name in diffs else None,
            "bootstrap_replicates_used": len(boot[name]["pr_auc"]),
            "per_fold_pr_auc": [fold_result[name]["pr_auc"] for fold_result in per_fold if name in fold_result],
            "at_validation_fpr_1pct_summed_over_folds": finish_counts(thresholded_total[name]["at_validation_fpr_1pct"]),
            "at_validation_max_f1_summed_over_folds": finish_counts(thresholded_total[name]["at_validation_max_f1"]),
            "takeovers_caught_by_test_month": {key: breakdown(months, np.concatenate(parts)) for key, parts in
                                               pooled_flags[name].items()},
            "takeovers_caught_by_asn_campaign": {key: breakdown(campaigns, np.concatenate(parts)) for key, parts in
                                                 pooled_flags[name].items()},
            "fit_seconds_per_fold": [s["chosen"][name]["fit_seconds"] for s in fold_stats if name in s["chosen"]],
            "score_microseconds_per_login_per_fold": [s["chosen"][name]["score_microseconds_per_login"]
                                                      for s in fold_stats if name in s["chosen"]],
        })
    for name, ok in complete.items():
        if not ok:
            models[name] = {"incomplete": f"ran in {len(pooled_scores[name])} of {args.folds} folds; no pooled result"}
    return {
        "variant": variant,
        "rtt_features": "excluded" if drop_rtt else "included",
        "features": features,
        "folds": args.folds,
        "pooled_test": {"rows": int(len(rows)), "users": int(len(uniques)), "positives": int(y.sum()),
                        "negatives": int((~y).sum())},
        "fold_details": fold_stats,
        "models": models,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--variants", default=",".join(VARIANTS))
    parser.add_argument("--no-rtt-variants", default="user", help="variants also run without the RTT features")
    parser.add_argument("--folds", type=int, default=5)
    parser.add_argument("--bootstrap", type=int, default=200)
    parser.add_argument("--neg-train", type=int, default=1_000_000)
    parser.add_argument("--user-fraction", type=float, default=1.0)
    parser.add_argument("--threads", type=int, default=6)
    parser.add_argument("--tag", default="")
    args = parser.parse_args()
    variants = [v for v in args.variants.split(",") if v]
    no_rtt = {v for v in args.no_rtt_variants.split(",") if v}
    unknown = (set(variants) | no_rtt) - set(VARIANTS)
    if unknown:
        raise SystemExit(f"unknown variants: {sorted(unknown)}")
    set_low_priority()
    import sklearn
    import xgboost as xgb

    started = time.time()
    log("checking the archive MD5")
    if md5(DATA) != EXPECTED_MD5:
        raise SystemExit("MD5 mismatch")
    profile: dict = {}
    df = load_compact(profile)
    if args.user_fraction < 1.0:
        keep_ato = set(df.loc[df["label"], "user"].unique())
        sampled = (pd.util.hash_array(df["user"].to_numpy()) % 10_000) < args.user_fraction * 10_000
        df = df[sampled | df["user"].isin(keep_ato)].reset_index(drop=True)
    last_label = pd.to_datetime(int(df.loc[df["label"], "ts"].max()), unit="ms", utc=True)
    label_end = (last_label + pd.offsets.MonthBegin(1)).normalize()
    to_ms = lambda stamp: int(stamp.value // 1_000_000)  # noqa: E731
    label_end_ms = to_ms(label_end)
    train_end, val_end = to_ms(label_end - pd.DateOffset(months=4)), to_ms(label_end - pd.DateOffset(months=2))
    df = df[df["ts"] < label_end_ms].reset_index(drop=True)
    log("causal features")
    df = rf.add_causal_features(df)
    keep = sorted(set(["user", "label", "ts", "prior_success"] + rf.CATEGORICAL
                      + [f"seen_{n}" for n in rf.FREEMAN_FEATURES]
                      + [f for f in rf.ML_FEATURES if not f.startswith("logfreq_")]))
    succ = df.loc[df["success"].to_numpy(), keep].reset_index(drop=True)
    del df
    period = np.where(succ["ts"] < train_end, 0, np.where(succ["ts"] < val_end, 1, 2)).astype(np.int8)
    log(f"{len(succ):,} successful logins, {int(succ['label'].sum())} takeovers, {succ['user'].nunique():,} users")
    out_name = f"results_user_heldout{('_' + args.tag) if args.tag else ''}.json"
    results: dict = {
        "purpose": ("user-held-out, user+time-held-out and campaign-held-out evaluation; offline research only; "
                    "no model is connected to the platform"),
        "population": "successful logins inside the labelled window (Feb-Nov 2020)",
        "excluded_inputs": sorted(rf.FORBIDDEN_INPUTS),
        "candidate_settings_note": ("candidate hyperparameters were narrowed to settings that did well in the "
                                    "time-split experiment; each fold still chooses among them on its own inner "
                                    "validation part"),
        "runs": [],
    }
    for variant in variants:
        for drop_rtt in ([False, True] if variant in no_rtt else [False]):
            log(f"variant {variant}{' without RTT' if drop_rtt else ''}")
            results["runs"].append(run_variant(succ, period, variant, drop_rtt, args, args.threads))
            results["environment"] = {
                "python": platform.python_version(), "pandas": pd.__version__, "numpy": np.__version__,
                "scikit_learn": sklearn.__version__, "xgboost": xgb.__version__, "platform": platform.platform(),
                "runtime_minutes": round((time.time() - started) / 60, 1), "bootstrap_replicates": args.bootstrap,
                "negatives_sampled_for_training": args.neg_train, "user_fraction": args.user_fraction,
                "seed": SEED, "md5": EXPECTED_MD5,
            }
            (OUT / out_name).write_text(json.dumps(results, indent=2, default=float), encoding="utf-8")
    log("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
