"""Tests for the offline RBA research pipeline (synthetic mini frames only; no platform access)."""
import ast
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import rba_features as rf  # noqa: E402


def raw(rows):
    columns = [rf.COL_TS, rf.COL_USER, rf.COL_RTT, rf.COL_IP, rf.COL_COUNTRY, rf.COL_REGION, rf.COL_CITY, rf.COL_ASN,
               rf.COL_UA, rf.COL_BROWSER, rf.COL_OS, rf.COL_DEVICE, rf.COL_SUCCESS, rf.COL_ATTACK_IP, rf.COL_ATO]
    return pd.DataFrame(rows, columns=columns)


def row(ts, user, ip="10.0.0.1", success="True", ato="False", device="desktop", rtt=50.0, ua="UA-1"):
    return [ts, user, rtt, ip, "NO", "-", "-", 29695, ua, "Chrome 90", "Windows 10", device, success, "False", ato]


def frame(rows):
    return rf.compact_chunk(raw(rows))


def test_compact_chunk_parses_the_published_formats():
    df = frame([row("2020-02-03 12:43:30.772", -4324475583306591935), row("2020-02-03 12:43:43.549", 7, rtt=None)])
    assert df["ts"].iloc[1] - df["ts"].iloc[0] == 12777
    assert df["user"].iloc[0] == -4324475583306591935
    assert np.isnan(df["rtt"].iloc[1])
    assert df["ip"].dtype == np.uint64 and "IP Address" not in df.columns  # raw strings are not kept


def test_invalid_input_is_refused():
    with pytest.raises(ValueError):
        rf.compact_chunk(raw([row("2020-02-03 12:00:00.000", 1)]).drop(columns=[rf.COL_ATO]))
    bad = raw([row("2020-02-03 12:00:00.000", 1, success="maybe")])
    with pytest.raises(ValueError):
        rf.compact_chunk(bad)


def test_causal_features_never_see_the_current_or_a_later_login():
    df = rf.add_causal_features(frame([
        row("2020-02-03 10:00:00.000", 1, ip="1.1.1.1"),
        row("2020-02-03 11:00:00.000", 1, ip="2.2.2.2", success="False"),
        row("2020-02-03 12:00:00.000", 1, ip="2.2.2.2"),
        row("2020-02-03 13:00:00.000", 1, ip="2.2.2.2"),
    ]))
    assert df["prior_success"].tolist() == [0, 1, 1, 2]
    # A failed attempt does not make its IP "seen": history counts successful logins only.
    assert df["new_ip"].tolist() == [1, 1, 1, 0]
    assert df["fails_since_success"].tolist() == [0, 0, 1, 0]
    assert df["hours_since_success"].round(3).tolist() == [-1.0, 1.0, 2.0, 1.0]


def test_users_do_not_leak_into_each_other():
    df = rf.add_causal_features(frame([
        row("2020-02-03 10:00:00.000", 1, ip="1.1.1.1"),
        row("2020-02-03 11:00:00.000", 2, ip="1.1.1.1"),
    ]))
    assert df.set_index("user")["new_ip"].to_dict() == {1: 1, 2: 1}


def test_unknown_device_and_missing_rtt_are_handled():
    df = rf.add_causal_features(frame([
        row("2020-02-03 10:00:00.000", 1, device="desktop"),
        row("2020-02-03 11:00:00.000", 1, device=None, rtt=None),
    ]))
    assert df["new_device"].tolist() == [1, 1]
    assert df["rtt_missing"].tolist() == [0, 1]
    assert np.isfinite(df["log_rtt"]).all()


def test_forbidden_inputs_are_rejected_and_not_in_the_feature_list():
    rf.check_no_forbidden_inputs(rf.ML_FEATURES)
    for name in ("user", "label", "attack_ip", rf.COL_USER):
        with pytest.raises(ValueError):
            rf.check_no_forbidden_inputs(rf.ML_FEATURES + [name])


def test_freeman_score_ranks_an_unseen_login_as_riskier():
    history = [row(f"2020-02-0{d} 10:00:00.000", 1, ip="1.1.1.1") for d in range(1, 9)]
    df = rf.add_causal_features(frame(history + [
        row("2020-02-09 10:00:00.000", 1, ip="1.1.1.1"),
        row("2020-02-09 11:00:00.000", 1, ip="9.9.9.9", ua="UA-NEW"),
    ]))
    freqs = rf.global_frequencies(df.iloc[:8])
    score = rf.freeman_log_score(df.iloc[8:], freqs, n_users=1000, total_logins=1000)
    assert score[1] > score[0]
    assert np.isfinite(score).all()


def test_global_frequencies_come_only_from_the_training_rows():
    df = rf.add_causal_features(frame([
        row("2020-02-03 10:00:00.000", 1, device="desktop"),
        row("2020-12-03 10:00:00.000", 2, device="tablet"),
    ]))
    freqs = rf.global_frequencies(df.iloc[:1])
    out = rf.add_global_frequency_features(df, freqs)
    assert out["logfreq_device"].iloc[1] < out["logfreq_device"].iloc[0]  # unseen in training: lowest frequency


def test_the_research_code_does_not_import_the_platform_or_network_clients():
    for module in sorted(p.name for p in HERE.glob("*.py")):
        tree = ast.parse((HERE / module).read_text(encoding="utf-8"))
        imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
        imported |= {node.module.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
        assert not imported & {"app", "pymongo", "httpx", "requests", "fastapi"}, module


def test_seeded_sampling_is_reproducible():
    a = np.random.default_rng(20261125).choice(1000, size=10, replace=False)
    b = np.random.default_rng(20261125).choice(1000, size=10, replace=False)
    assert a.tolist() == b.tolist()
