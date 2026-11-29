"""Markdown tables for the user-held-out evaluation, taken only from results_user_heldout.json."""
import json
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rba_paths import OUT  # noqa: E402
NAMES = {"M0_freeman": "M0 Freeman", "M1_logistic_regression": "M1 LR", "M2_random_forest": "M2 RF",
         "M3_isolation_forest": "M3 IF", "M4_xgboost": "M4 XGBoost"}
ORDER = list(NAMES)


def f(value, digits=4):
    if value is None:
        return "–"
    if isinstance(value, list):
        return "[" + "; ".join(f(v, digits) for v in value) + "]"
    if isinstance(value, float):
        return f"{value:.{digits}f}".replace(".", ",")
    return str(value)


def main(path: Path) -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    data = json.loads(path.read_text(encoding="utf-8"))
    print(f"runtime {data['environment']['runtime_minutes']} min, bootstrap {data['environment']['bootstrap_replicates']}")
    for run in data["runs"]:
        print(f"\n### {run['variant']} (RTT {run['rtt_features']}), {run['folds']} folds")
        pooled = run["pooled_test"]
        print(f"pooled test: {pooled['rows']:,} rows, {pooled['users']:,} users, {pooled['positives']} positives")
        print("\n| Fold | Train rows / users / ATO | Validation rows / users / ATO | Test rows / users / ATO | User overlap | Shared ATO ASN / country |")
        print("|---|---|---|---|---|---|")
        for fold in run["fold_details"]:
            t, v, s = fold["train"], fold["validation"], fold["test"]
            print(f"| {fold['fold']} | {t['rows']:,} / {t['users']:,} / {t['positives']} | {v['rows']:,} / {v['users']:,} / {v['positives']} | "
                  f"{s['rows']:,} / {s['users']:,} / {s['positives']} | {fold['user_overlap_test_vs_train_or_validation']} | "
                  f"{fold['ato_asn_shared_by_test_and_training_takeovers']} / {fold['ato_country_shared_by_test_and_training_takeovers']} |")
        print("\n| Model | Pooled PR-AUC [95% CI] | Pooled ROC-AUC [95% CI] | PR-AUC − M0 [95% CI] | PR-AUC per fold |")
        print("|---|---|---|---|---|")
        for name in ORDER:
            m = run["models"].get(name)
            if not m:
                continue
            if "incomplete" in m:
                print(f"| {NAMES[name]} | {m['incomplete']} | | | |")
                continue
            folds = ", ".join(f(v, 3) for v in m["per_fold_pr_auc"])
            print(f"| {NAMES[name]} | {f(m['pooled_test_pr_auc'])} {f(m['pooled_test_pr_auc_ci95_user_bootstrap'])} | "
                  f"{f(m['pooled_test_roc_auc'], 3)} {f(m['pooled_test_roc_auc_ci95_user_bootstrap'], 3)} | "
                  f"{f(m['pr_auc_minus_m0_ci95'])} | {folds} |")
        print("\n| Model | Threshold | TP | FP | FN | Precision | Recall | F1 | FPR | FNR |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        for name in ORDER:
            m = run["models"].get(name)
            if not m or "incomplete" in m:
                continue
            for label, key in (("validation 1% FPR", "at_validation_fpr_1pct_summed_over_folds"),
                               ("validation max-F1", "at_validation_max_f1_summed_over_folds")):
                c = m[key]
                print(f"| {NAMES[name]} | {label} | {c['tp']} | {c['fp']:,} | {c['fn']} | {f(c['precision'])} | "
                      f"{f(c['recall'], 3)} | {f(c['f1'], 3)} | {f(c['fpr'], 4)} | {f(c['fnr'], 3)} |")
        chosen = {name: [fold["chosen"].get(name, {}).get("parameters") if isinstance(fold["chosen"].get(name), dict)
                         else fold["chosen"].get(name) for fold in run["fold_details"]] for name in ORDER}
        print("\nchosen per fold:", json.dumps(chosen))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT / "results_user_heldout.json")
