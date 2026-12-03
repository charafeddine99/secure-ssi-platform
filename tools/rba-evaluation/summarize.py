"""Prints the experiment results as Markdown tables (numbers taken only from results*.json)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rba_paths import OUT  # noqa: E402


def fmt(value, digits=4):
    if value is None:
        return "–"
    if isinstance(value, list):
        return "[" + ", ".join(fmt(v, digits) for v in value) + "]"
    return f"{value:.{digits}f}" if isinstance(value, float) else str(value)


def table(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    design = data["design"]
    print(f"### {path.name}\n")
    print(f"- rows {design['rows']}, positives {design['positives']}, dropped features {design.get('features_dropped_for_ablation', [])}")
    print(f"- supervised training rows {design.get('supervised_training_rows')}\n")
    print("| Model | Seçilen parametre (doğrulama PR-AUC) | Test PR-AUC [%95 GA] | Test ROC-AUC [%95 GA] | PR-AUC − M0 [%95 GA] | Gecikme (µs/giriş) |")
    print("|---|---|---|---|---|---|")
    for name, m in data["models"].items():
        chosen = m.get("chosen") or {}
        params = chosen.get("parameters")
        val = chosen.get("validation_pr_auc")
        print(f"| {name} | {params} ({fmt(val)}) | {fmt(m['test_pr_auc'])} {fmt(m['test_pr_auc_ci95_user_bootstrap'])} | "
              f"{fmt(m['test_roc_auc'])} {fmt(m['test_roc_auc_ci95_user_bootstrap'])} | {fmt(m.get('pr_auc_minus_m0_ci95'))} | "
              f"{fmt(m.get('detection_latency_us_per_login'), 2)} |")
    print()
    print("| Model | Eşik | TP | FP | FN | Kesinlik | Duyarlılık | F1 | FPR | FNR |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for name, m in data["models"].items():
        for label, key in (("doğrulamada %1 FPR", "at_validation_fpr_1pct"), ("doğrulamada en iyi F1", "at_validation_max_f1")):
            r = m[key]
            print(f"| {name} | {label} | {r['tp']} | {r['fp']} | {r['fn']} | {fmt(r['precision'])} | {fmt(r['recall'])} | "
                  f"{fmt(r['f1'])} | {fmt(r['fpr'], 5)} | {fmt(r['fnr'])} |")
    if data.get("not_run"):
        print(f"\nnot run: {data['not_run']}")
    if data.get("feature_importance_top10"):
        print(f"\nfeature importance: {data['feature_importance_top10']}")
    print(f"\nenvironment: {data.get('environment')}\n")


if __name__ == "__main__":
    for name in sys.argv[1:] or ["results.json"]:
        table(OUT / name)
