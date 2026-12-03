"""Feature importances of the saved tree models from the main run (research only)."""
import json
import sys
from pathlib import Path

import joblib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rba_features as rf  # noqa: E402

from rba_paths import OUT as EVIDENCE, WORK  # noqa: E402

OUT = EVIDENCE / "feature_importance_main_run.json"

result = {}
for name in ("M2_random_forest", "M4_xgboost"):
    path = WORK / f"{name}.joblib"
    if not path.exists():
        result[name] = "model file not found"
        continue
    model = joblib.load(path)
    ranked = sorted(zip(rf.ML_FEATURES, model.feature_importances_.tolist()), key=lambda pair: -pair[1])
    result[name] = [[feature, round(float(value), 4)] for feature, value in ranked]
OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
for name, ranked in result.items():
    print(name, ranked[:8] if isinstance(ranked, list) else ranked)
