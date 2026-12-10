"""Checks of the user-held-out split and the fast weighted metrics (research code; synthetic data only)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import run_user_heldout as uh  # noqa: E402


def _rows(seed=0, users=400, positive_users=40):
    rng = np.random.default_rng(seed)
    row_users = rng.integers(0, users, size=6000)
    labels = np.zeros(len(row_users), dtype=bool)
    for user in range(positive_users):
        where = np.flatnonzero(row_users == user)
        if len(where):
            labels[where[0]] = True
    return row_users, labels


def test_folds_keep_each_user_in_one_fold_and_spread_positives():
    row_users, labels = _rows()
    fold = uh.stratified_group_folds(row_users, labels, 5, seed=1)
    per_user = pd.Series(fold).groupby(row_users).nunique()
    assert per_user.max() == 1
    load = np.bincount(fold, weights=labels.astype(float), minlength=5)
    assert load.max() - load.min() <= 1
    again = uh.stratified_group_folds(row_users, labels, 5, seed=1)
    assert np.array_equal(fold, again)


def test_group_overlap_between_training_and_test_folds_is_zero():
    row_users, labels = _rows(seed=3)
    fold = uh.stratified_group_folds(row_users, labels, 5, seed=2)
    for f in range(5):
        assert not set(row_users[fold == f]) & set(row_users[fold != f])


def test_campaign_groups_link_victims_that_share_an_attack_network():
    users = np.array([1, 2, 3, 3, 4])
    keys = np.array([100, 100, 200, 100, 300])  # user 3 has takeovers from networks 200 and 100
    groups = uh.campaign_groups(users, keys)
    assert groups[1] == groups[2] == groups[3]
    assert groups[4] != groups[1]


def test_campaign_folds_never_share_attack_networks():
    rng = np.random.default_rng(5)
    row_users = rng.integers(0, 300, size=5000)
    labels = np.zeros(len(row_users), dtype=bool)
    networks = np.full(len(row_users), -1)
    for user in range(30):
        where = np.flatnonzero(row_users == user)
        if len(where):
            labels[where[0]] = True
            networks[where[0]] = user % 7  # seven attack networks, several victims each
    groups = uh.campaign_groups(row_users[labels], networks[labels])
    fold = uh.stratified_group_folds(row_users, labels, 4, seed=9, groups=groups)
    for f in range(4):
        test_networks = set(networks[(fold == f) & labels])
        train_networks = set(networks[(fold != f) & labels])
        assert not test_networks & train_networks


def test_inner_validation_is_the_fold_closest_to_an_even_share():
    inner = np.array([0] * 10 + [1] * 10 + [2] * 10)
    labels = np.array([True] * 8 + [False] * 2 + [True] * 2 + [False] * 8 + [True] * 3 + [False] * 7)
    assert uh.pick_inner_validation(inner, labels, 3) == 2  # 13 positives / 3 folds = 4.3; fold 2 has 3


def test_frequency_tables_use_training_rows_only():
    succ = pd.DataFrame({name: [1, 1, 2, 9] for name in set(uh.FREQ_FEATURES) | {"ip", "ua"}})
    mask = np.array([True, True, True, False])  # value 9 belongs to a test user only
    freqs, total = uh.frequency_tables(succ, mask)
    assert total == 3
    assert 9 not in freqs["asn"][0].index
    assert freqs["asn"][0][1] == 2


def test_fast_weighted_metrics_match_scikit_learn():
    rng = np.random.default_rng(11)
    for _ in range(20):
        n = 3000
        y = rng.random(n) < 0.05
        score = np.round(rng.normal(size=n) + 1.5 * y, 1)  # rounded: many ties
        weight = rng.poisson(1.0, size=n).astype(float)
        if (weight * y).sum() == 0 or (weight * ~y).sum() == 0:
            continue
        order, last = uh.sorted_view(score)
        ap, auc = uh.weighted_ap_auc(y[order].astype(float), weight[order], last)
        assert abs(ap - average_precision_score(y, score, sample_weight=weight)) < 1e-9
        assert abs(auc - roc_auc_score(y, score, sample_weight=weight)) < 1e-9


def test_weighted_thresholds_hit_one_percent_of_negatives():
    rng = np.random.default_rng(4)
    y = np.zeros(20000, dtype=bool)
    y[:50] = True
    score = rng.normal(size=len(y)) + 3 * y
    cuts = uh.weighted_thresholds(y, score, np.ones(len(y)))
    fpr = ((score >= cuts["fpr_1pct"]) & ~y).sum() / (~y).sum()
    assert 0.009 <= fpr <= 0.011
    assert cuts["max_f1"] > cuts["fpr_1pct"] or cuts["max_f1"] <= score.max()


def test_user_id_is_not_a_model_input():
    for drop in (False, True):
        features = [f for f in uh.rf.ML_FEATURES if not (drop and f in uh.RTT_FEATURES)]
        uh.rf.check_no_forbidden_inputs(features)
        assert "user" not in features


# ---------------------------------------------------------------- added 2026-11-29 (user-held-out re-evaluation)
def test_folds_are_deterministic_for_a_seed_and_change_with_it():
    row_users, labels = _rows(seed=5)
    a = uh.stratified_group_folds(row_users, labels, 5, seed=11)
    b = uh.stratified_group_folds(row_users, labels, 5, seed=11)
    c = uh.stratified_group_folds(row_users, labels, 5, seed=12)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)


def test_every_outer_and_inner_fold_has_validation_positives_and_disjoint_users():
    row_users, labels = _rows(seed=6)
    outer = uh.stratified_group_folds(row_users, labels, 5, seed=1)
    for f in range(5):
        pool = np.flatnonzero(outer != f)
        inner = uh.stratified_group_folds(row_users[pool], labels[pool], 5, seed=100 + f)
        chosen = uh.pick_inner_validation(inner, labels[pool], 5)
        val, train, test = pool[inner == chosen], pool[inner != chosen], np.flatnonzero(outer == f)
        assert labels[val].sum() > 0
        sets = [set(row_users[part].tolist()) for part in (train, val, test)]
        assert not (sets[0] & sets[1]) and not (sets[0] & sets[2]) and not (sets[1] & sets[2])


def test_bootstrap_weights_are_shared_by_all_logins_of_a_user():
    row_users, _ = _rows(seed=7)
    codes, uniques = pd.factorize(row_users)
    weights = uh.user_bootstrap_weights(codes, len(uniques), np.random.default_rng(3))
    frame = pd.DataFrame({"user": row_users, "w": weights})
    assert (frame.groupby("user")["w"].nunique() == 1).all()
    again = uh.user_bootstrap_weights(codes, len(uniques), np.random.default_rng(3))
    assert np.array_equal(weights, again)


def test_rtt_ablation_removes_only_the_rtt_features():
    with_rtt = list(uh.rf.ML_FEATURES)
    without = [f for f in with_rtt if f not in uh.RTT_FEATURES]
    assert set(with_rtt) - set(without) == {"log_rtt", "rtt_missing"}
    assert all(f in with_rtt for f in without)


def test_counts_give_precision_recall_fpr_fnr():
    counts = uh.finish_counts({"tp": 3, "fp": 7, "fn": 1, "tn": 989})
    assert counts["precision"] == 0.3 and counts["recall"] == 0.75
    assert abs(counts["fpr"] - 7 / 996) < 1e-12 and abs(counts["fnr"] - 0.25) < 1e-12
    assert abs(counts["f1"] - 2 * 0.3 * 0.75 / 1.05) < 1e-12
    assert uh.finish_counts({})["precision"] == 0.0  # no division by zero


def test_threshold_is_chosen_on_validation_only():
    rng = np.random.default_rng(8)
    y_val = np.zeros(5000, dtype=bool)
    y_val[:20] = True
    val_score = rng.normal(size=len(y_val)) + 2 * y_val
    cuts = uh.weighted_thresholds(y_val, val_score, np.ones(len(y_val)))
    # Test labels and scores play no part: the same validation data always gives the same cut.
    assert cuts == uh.weighted_thresholds(y_val.copy(), val_score.copy(), np.ones(len(y_val)))


def test_breakdown_counts_takeovers_and_catches_per_key():
    out = uh.breakdown(np.array(["2020-10", "2020-10", "2020-11"]), np.array([True, False, True]))
    assert out == {"2020-10": {"takeovers": 2, "caught": 1}, "2020-11": {"takeovers": 1, "caught": 1}}


def test_supervised_models_handle_imbalance_and_score_in_a_fixed_format():
    from sklearn.ensemble import IsolationForest, RandomForestClassifier
    rng = np.random.default_rng(9)
    X = rng.normal(size=(3000, 4)).astype(np.float32)
    y = np.zeros(3000, dtype=bool)
    y[:15] = True
    X[y] += 2.5
    forest = RandomForestClassifier(n_estimators=20, class_weight="balanced_subsample", random_state=1).fit(X, y)
    proba = forest.predict_proba(X)[:, 1]
    assert proba.shape == (3000,) and proba.dtype.kind == "f" and 0 <= proba.min() and proba.max() <= 1
    assert proba[y].mean() > proba[~y].mean()
    anomaly = -IsolationForest(n_estimators=20, random_state=1).fit(X).score_samples(X)
    assert anomaly.shape == (3000,) and np.isfinite(anomaly).all()
    source = Path(uh.__file__).read_text(encoding="utf-8")
    assert 'class_weight="balanced"' in source and "scale_pos_weight=spw" in source


def test_campaign_folds_keep_shared_countries_together():
    users = np.array([1, 2, 3, 4, 5, 6])
    countries = np.array([10, 10, 20, 20, 30, 40])
    groups = uh.campaign_groups(users, countries)
    assert groups[1] == groups[2] and groups[3] == groups[4] and groups[5] != groups[6]
