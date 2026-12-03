"""Markdown tables for the user-held-out evaluation report, read only from the saved result files.

Usage: python -I report_tables.py <results_user_heldout_*.json> [<more files>]
Prints Markdown. Nothing is recomputed from data; every number comes from the JSON written by run_user_heldout.py.
"""
from __future__ import annotations

import json
import sys
from itertools import combinations
from pathlib import Path

import numpy as np

NAMES = {"M0_freeman": "M0 Freeman", "M1_logistic_regression": "M1 LR", "M2_random_forest": "M2 RF",
         "M3_isolation_forest": "M3 IF", "M4_xgboost": "M4 XGBoost"}
CUTS = (("val. 1% FPR", "at_validation_fpr_1pct"), ("val. max-F1", "at_validation_max_f1"))


def g(v, d=3):
    if v is None:
        return "–"
    if isinstance(v, list):
        return "[" + ", ".join(g(x, d) for x in v) + "]"
    if isinstance(v, float):
        return f"{v:.{d}g}" if abs(v) < 1e-3 and v != 0 else f"{v:.{d}f}"
    return f"{v:,}" if isinstance(v, int) else str(v)


def label(run):
    return f"{run['variant']}" + ("" if run["rtt_features"] == "included" else " / no RTT")


def spearman(a, b):
    ra, rb = np.argsort(np.argsort(a)), np.argsort(np.argsort(b))
    return float(np.corrcoef(ra, rb)[0, 1])


def main(paths):
    sys.stdout.reconfigure(encoding="utf-8")
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        env = data["environment"]
        print(f"\n## {Path(path).name}: bootstrap {env['bootstrap_replicates']}, runtime {env['runtime_minutes']} min, seed {env['seed']}")
        for run in data["runs"]:
            p = run["pooled_test"]
            print(f"\n### {label(run)}: {run['folds']} folds, pooled test {p['rows']:,} logins, {p['users']:,} users, {p['positives']} takeovers")
            print("\n| Fold | train logins/users/ATO | validation logins/users/ATO | test logins/users/ATO | user overlap | sampled negatives |")
            print("|---|---|---|---|---|---|")
            for fd in run["fold_details"]:
                t, v, s = fd["train"], fd["validation"], fd["test"]
                print(f"| {fd['fold']} | {t['rows']:,}/{t['users']:,}/{t['positives']} | {v['rows']:,}/{v['users']:,}/{v['positives']} | "
                      f"{s['rows']:,}/{s['users']:,}/{s['positives']} | {fd['user_overlap_test_vs_train_or_validation']} | "
                      f"{fd['supervised_training_sample']['negatives_sampled']:,} |")
            print("\n| Model | PR-AUC [95% CI] | ROC-AUC [95% CI] | PR-AUC − M0 [95% CI] | per-fold PR-AUC (min–max) |")
            print("|---|---|---|---|---|")
            for k, n in NAMES.items():
                m = run["models"].get(k)
                if not m or "incomplete" in m:
                    continue
                pf = m["per_fold_pr_auc"]
                print(f"| {n} | {g(m['pooled_test_pr_auc'])} {g(m['pooled_test_pr_auc_ci95_user_bootstrap'])} | "
                      f"{g(m['pooled_test_roc_auc'])} {g(m['pooled_test_roc_auc_ci95_user_bootstrap'])} | "
                      f"{g(m.get('pr_auc_minus_m0_ci95'))} | {g(min(pf))}–{g(max(pf))} |")
            print("\n| Model | threshold | TP | FP | FN | TN | Precision | Recall | F1 | FPR | FNR |")
            print("|---|---|---|---|---|---|---|---|---|---|---|")
            for k, n in NAMES.items():
                m = run["models"].get(k)
                if not m or "incomplete" in m:
                    continue
                for cl, ck in CUTS:
                    c = m[ck + "_summed_over_folds"]
                    print(f"| {n} | {cl} | {c['tp']} | {c['fp']:,} | {c['fn']} | {c['tn']:,} | {g(c['precision'], 4)} | "
                          f"{g(c['recall'])} | {g(c['f1'], 4)} | {g(c['fpr'], 4)} | {g(c['fnr'])} |")
            if "takeovers_caught_by_test_month" in run["models"]["M4_xgboost"]:
                months = list(run["models"]["M4_xgboost"]["takeovers_caught_by_test_month"]["at_validation_fpr_1pct"])
                print("\n| Model (val. 1% FPR) | " + " | ".join(months) + " |")
                print("|---|" + "---|" * len(months))
                tot = run["models"]["M4_xgboost"]["takeovers_caught_by_test_month"]["at_validation_fpr_1pct"]
                print("| takeovers | " + " | ".join(str(tot[mo]["takeovers"]) for mo in months) + " |")
                for k, n in NAMES.items():
                    m = run["models"][k]["takeovers_caught_by_test_month"]["at_validation_fpr_1pct"]
                    print(f"| {n} | " + " | ".join(str(m[mo]["caught"]) for mo in months) + " |")
                print("\n| Model | cut | ASN campaigns | fully caught | none caught | 3 largest (caught/size) | singletons caught |")
                print("|---|---|---|---|---|---|---|")
                for k, n in NAMES.items():
                    for cl, ck in CUTS:
                        c = run["models"][k]["takeovers_caught_by_asn_campaign"][ck]
                        vals = list(c.values())
                        top = sorted(c.items(), key=lambda kv: -kv[1]["takeovers"])[:3]
                        singles = [v for v in vals if v["takeovers"] == 1]
                        print(f"| {n} | {cl} | {len(vals)} | {sum(v['caught'] == v['takeovers'] for v in vals)} | "
                              f"{sum(v['caught'] == 0 for v in vals)} | {', '.join(str(v['caught']) + '/' + str(v['takeovers']) for _, v in top)} | "
                              f"{sum(v['caught'] for v in singles)}/{len(singles)} |")
                print("\n| Model | chosen setting per fold | fit s (mean) | score µs/login (mean) |")
                print("|---|---|---|---|")
                for k, n in NAMES.items():
                    m = run["models"][k]
                    chosen = [fd["chosen"][k]["parameters"] for fd in run["fold_details"]]
                    uniq = {c: chosen.count(c) for c in chosen}
                    print(f"| {n} | {'; '.join(f'{c} ×{u}' for c, u in uniq.items())} | {np.mean(m['fit_seconds_per_fold']):.1f} | "
                          f"{np.mean(m['score_microseconds_per_login_per_fold']):.2f} |")
                for k in ("M2_random_forest", "M4_xgboost"):
                    imps = [fd["feature_importance"][k] for fd in run["fold_details"]]
                    feats = list(imps[0])
                    mat = np.array([[imp[f] for f in feats] for imp in imps])
                    rho = [spearman(mat[i], mat[j]) for i, j in combinations(range(len(mat)), 2)]
                    tops = [set(np.array(feats)[np.argsort(-row)[:5]]) for row in mat]
                    common = set.intersection(*tops)
                    mean = mat.mean(0)
                    order = np.argsort(-mean)[:6]
                    print(f"\n{NAMES[k]} importance: pairwise fold Spearman min {min(rho):.2f} mean {np.mean(rho):.2f}; "
                          f"top-5 shared by all folds: {sorted(common)}; mean top-6: "
                          + ", ".join(f"{feats[i]} {mean[i]:.3f} (sd {mat[:, i].std():.3f})" for i in order))


if __name__ == "__main__":
    main(sys.argv[1:])
