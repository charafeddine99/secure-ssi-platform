"""The re-run of the user-held-out evaluation must reproduce the earlier saved results exactly.

Compares aggregate result files only (rba_paths.OUT); skipped when they are absent (fresh checkout).
Timing fields differ between runs and are ignored; every metric, count and chosen setting must match.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rba_paths import OUT as EVIDENCE  # noqa: E402
TIMING = ("seconds", "minutes", "microseconds", "latency_us")


def _differences(old, new, path=""):
    if any(word in path for word in TIMING):
        return []
    if isinstance(old, dict):
        if isinstance(new, dict) and "parameters" in new and isinstance(old, str):
            return [] if new["parameters"].startswith(old) else [path]
        return [d for k in old for d in (_differences(old[k], new[k], f"{path}/{k}") if k in new else [f"{path}/{k} missing"])]
    if isinstance(old, list):
        if len(old) != len(new):
            return [path]
        return [d for i, (a, b) in enumerate(zip(old, new)) for d in _differences(a, b, f"{path}[{i}]")]
    if isinstance(old, str) and isinstance(new, dict):
        return [] if new.get("parameters", "").startswith(old) else [path]
    if isinstance(old, float):
        return [] if abs(old - new) <= 1e-12 else [path]
    return [] if old == new else [path]


def _pair(old_name, new_name):
    old, new = EVIDENCE / "previous" / old_name, EVIDENCE / new_name
    if not (old.exists() and new.exists()):
        pytest.skip(f"{old_name} or {new_name} not present")
    return json.loads(old.read_text(encoding="utf-8")), json.loads(new.read_text(encoding="utf-8"))


def test_difference_helper_ignores_timing_and_catches_metric_changes():
    assert _differences({"a": 0.5, "fit_seconds": 1.0}, {"a": 0.5, "fit_seconds": 9.0}) == []
    assert _differences({"a": 0.5}, {"a": 0.51}) == ["/a"]
    assert _differences({"m": "none"}, {"m": {"parameters": "none (no training)", "fit_seconds": 0.0}}) == []


def test_user_held_out_rerun_reproduces_the_saved_results():
    old, new = _pair("results_user_heldout.json", "results_user_heldout_repro.json")
    assert old["environment"]["seed"] == new["environment"]["seed"]
    old_runs = [r for r in old["runs"]]
    new_runs = [r for r in new["runs"] if any(o["variant"] == r["variant"] and o["rtt_features"] == r["rtt_features"]
                                              for o in old_runs)]
    assert _differences(old_runs, new_runs) == []


@pytest.mark.parametrize("old_name,new_name", [("results.json", "results_repro.json"),
                                               ("results_no_rtt.json", "results_repro_no_rtt.json")])
def test_time_split_rerun_reproduces_the_saved_results(old_name, new_name):
    old, new = _pair(old_name, new_name)
    keys = [k for k in old if k not in ("environment", "runtime_minutes", "generated_at")]
    assert _differences({k: old[k] for k in keys}, {k: new[k] for k in keys}) == []
