"""Offline risk-based authentication (RBA) features and the Freeman et al. baseline.

Research code only. It never touches the platform's databases or its live risk decisions. Input is the public,
synthesized "Login Data Set for Risk-Based Authentication" (Wiefling et al., Zenodo 10.5281/zenodo.6782156).

Design rules (see 06_rba_ml_experiment.md):
- every feature of a login is computed only from the same user's EARLIER successful logins (causal features);
- the user identifier, "Is Attack IP" and the label are never model inputs;
- the evaluation population is successful logins (the moment an RBA system scores a correct password);
- strings are reduced to 64-bit hashes; no raw IP address or user-agent string is kept after loading.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# Column names as they appear in the published CSV header (checked against the file before use).
COL_TS = "Login Timestamp"
COL_USER = "User ID"
COL_RTT = "Round-Trip Time [ms]"
COL_IP = "IP Address"
COL_COUNTRY = "Country"
COL_REGION = "Region"
COL_CITY = "City"
COL_ASN = "ASN"
COL_UA = "User Agent String"
COL_BROWSER = "Browser Name and Version"
COL_OS = "OS Name and Version"
COL_DEVICE = "Device Type"
COL_SUCCESS = "Login Successful"
COL_ATTACK_IP = "Is Attack IP"
COL_ATO = "Is Account Takeover"

HASHED_STRING_COLUMNS = {
    COL_IP: "ip",
    COL_COUNTRY: "country",
    COL_REGION: "region",
    COL_CITY: "city",
    COL_UA: "ua",
    COL_BROWSER: "browser",
    COL_OS: "os",
    COL_DEVICE: "device",
}
# Categorical login properties used for novelty flags and by the Freeman baseline.
CATEGORICAL = ["ip", "asn", "country", "region", "city", "ua", "browser", "os", "device"]
# Freeman et al. features as used in this baseline (IP and user agent with their sub-features).
FREEMAN_FEATURES = ["ip", "asn", "country", "ua", "browser", "os", "device"]
# Never allowed as model input.
FORBIDDEN_INPUTS = {"user", "label", "attack_ip", "success", "ts", COL_USER, COL_ATO, COL_ATTACK_IP}

_BOOL = {"true": True, "false": False, "1": True, "0": False}


def _to_bool(series: pd.Series) -> np.ndarray:
    text = series.astype("string").str.strip().str.lower()
    mapped = text.map(_BOOL)
    if mapped.isna().any():
        raise ValueError(f"{series.name}: unexpected boolean values {sorted(set(text[mapped.isna()].dropna()))[:5]}")
    return mapped.to_numpy(dtype=bool)


def _hash_strings(series: pd.Series) -> np.ndarray:
    """64-bit hash of each string; missing values map to one fixed hash (0)."""
    values = series.astype("string")
    hashed = pd.util.hash_array(values.fillna("").to_numpy(dtype=object), categorize=True)
    hashed[values.isna().to_numpy()] = 0
    return hashed.astype(np.uint64)


def _timestamp_ms(series: pd.Series) -> np.ndarray:
    """Milliseconds since the epoch (UTC). The published CSV uses "YYYY-MM-DD HH:MM:SS.fff"."""
    numeric = pd.to_numeric(series, errors="coerce")
    if numeric.notna().all():
        return numeric.to_numpy(dtype=np.int64)
    try:
        parsed = pd.to_datetime(series, utc=True, errors="raise", format="%Y-%m-%d %H:%M:%S.%f")
    except (ValueError, TypeError):
        parsed = pd.to_datetime(series, utc=True, errors="raise", format="mixed")
    # Explicit unit: pandas may hold parsed text at second, millisecond or microsecond resolution.
    return parsed.dt.as_unit("ms").astype("int64").to_numpy(dtype=np.int64)


def compact_chunk(raw: pd.DataFrame) -> pd.DataFrame:
    """Convert one raw CSV chunk into the compact numeric frame used everywhere else."""
    missing = [c for c in (COL_TS, COL_USER, COL_SUCCESS, COL_ATO, COL_ASN, *HASHED_STRING_COLUMNS) if c not in raw.columns]
    if missing:
        raise ValueError(f"missing columns: {missing}")
    out = pd.DataFrame({
        "ts": _timestamp_ms(raw[COL_TS]),
        "user": pd.to_numeric(raw[COL_USER], errors="raise").to_numpy(dtype=np.int64),
        "rtt": pd.to_numeric(raw[COL_RTT], errors="coerce").to_numpy(dtype=np.float32)
        if COL_RTT in raw.columns else np.full(len(raw), np.nan, dtype=np.float32),
        "asn": pd.to_numeric(raw[COL_ASN], errors="coerce").fillna(-1).to_numpy(dtype=np.int64),
        "success": _to_bool(raw[COL_SUCCESS]),
        "attack_ip": _to_bool(raw[COL_ATTACK_IP]) if COL_ATTACK_IP in raw.columns else np.zeros(len(raw), dtype=bool),
        "label": _to_bool(raw[COL_ATO]),
    })
    for source, name in HASHED_STRING_COLUMNS.items():
        out[name] = _hash_strings(raw[source])
    return out


def add_causal_features(frame: pd.DataFrame) -> pd.DataFrame:
    """Add features computed only from each user's earlier successful logins.

    The frame is sorted by user and time (ties keep file order). Counts are exclusive: a login never sees itself.
    """
    df = frame.sort_values(["user", "ts"], kind="mergesort").reset_index(drop=True)
    success = df["success"].to_numpy(dtype=np.int64)
    by_user = df.groupby("user", sort=False)
    df["prior_success"] = (by_user["success"].cumsum().to_numpy(dtype=np.int64) - success).astype(np.int64)
    failure = 1 - success
    df["_failure"] = failure
    cum_fail = by_user["_failure"].cumsum().to_numpy(dtype=np.int64) - failure
    users = df["user"]
    # Failures since the last earlier successful login: earlier failures minus those counted at that success.
    # Vectorised per-user shift + forward fill (no per-group Python callbacks).
    mark = pd.Series(np.where(success == 1, cum_fail.astype(np.float64), np.nan))
    last_fail_mark = mark.groupby(users, sort=False).shift(1).groupby(users, sort=False).ffill()
    df["fails_since_success"] = (cum_fail - last_fail_mark.fillna(0).to_numpy()).clip(min=0).astype(np.int64)
    ts_success = pd.Series(np.where(success == 1, df["ts"].to_numpy(dtype=np.float64), np.nan))
    last_success_ts = ts_success.groupby(users, sort=False).shift(1).groupby(users, sort=False).ffill()
    hours = (df["ts"].to_numpy(dtype=np.float64) - last_success_ts.to_numpy()) / 3_600_000.0
    df["hours_since_success"] = np.where(np.isnan(hours), -1.0, hours).astype(np.float32)
    for name in CATEGORICAL:
        prior_same = df.groupby(["user", name], sort=False)["success"].cumsum().to_numpy(dtype=np.int64) - success
        df[f"seen_{name}"] = prior_same.astype(np.int64)
        df[f"new_{name}"] = (prior_same == 0).astype(np.int8)
    df["hour"] = ((df["ts"] // 3_600_000) % 24).astype(np.int8)
    df["log_rtt"] = np.log1p(df["rtt"].fillna(-1).clip(lower=0)).astype(np.float32)
    df["rtt_missing"] = df["rtt"].isna().astype(np.int8)
    df["log_prior_success"] = np.log1p(df["prior_success"]).astype(np.float32)
    return df.drop(columns=["_failure"])


def global_frequencies(train: pd.DataFrame) -> dict[str, tuple[pd.Series, int]]:
    """Value frequencies over the TRAINING period's successful logins only."""
    successful = train[train["success"]]
    total = max(len(successful), 1)
    return {name: (successful[name].value_counts(), total) for name in CATEGORICAL}


def add_global_frequency_features(df: pd.DataFrame, freqs: dict[str, tuple[pd.Series, int]]) -> pd.DataFrame:
    out = df.copy()
    for name, (counts, total) in freqs.items():
        mapped = out[name].map(counts).fillna(0).to_numpy(dtype=np.float64)
        out[f"logfreq_{name}"] = np.log((mapped + 1.0) / (total + 1.0)).astype(np.float32)
    return out


ML_FEATURES = (
    [f"new_{n}" for n in CATEGORICAL]
    + [f"logfreq_{n}" for n in ["asn", "country", "browser", "os", "device"]]
    + ["hours_since_success", "fails_since_success", "hour", "log_rtt", "rtt_missing", "log_prior_success"]
)


def check_no_forbidden_inputs(columns: list[str]) -> None:
    bad = sorted(set(columns) & FORBIDDEN_INPUTS)
    if bad:
        raise ValueError(f"forbidden model inputs: {bad}")


def freeman_log_score(df: pd.DataFrame, freqs: dict[str, tuple[pd.Series, int]], n_users: int,
                      total_logins: int) -> np.ndarray:
    """Log of the Freeman et al. (2016) risk score in the form reported by Wiefling et al. (TOPS 2023):

        S_u(FV) = prod_k p(FV^k) / p(FV^k | u, legit) * p(u | attack) / p(u | legit)

    - p(FV^k): training-period frequency of the value; unseen values get 1/total_logins;
    - p(FV^k | u, legit): the user's earlier successful logins, smoothed toward the global distribution,
      (count_u(v) + alpha * p(v)) / (n_u + alpha) with alpha = 1. Without this, a value never seen anywhere got
      the same floor in both terms and counted as no risk at all (found by the unit tests); with it, a value new
      to the user raises the score by a factor n_u + 1 regardless of how rare it is globally;
    - p(u | attack) = 1/|U| (no attack data used); p(u | legit) = (earlier successful logins + 1) / total_logins.
    Not a verbatim replication: no hierarchical back-off between IP, ASN and country (documented in the report).
    Higher = riskier.
    """
    floor = 1.0 / max(total_logins, 1)
    alpha = 1.0
    prior = df["prior_success"].to_numpy(dtype=np.float64)
    log_score = np.zeros(len(df), dtype=np.float64)
    for name in FREEMAN_FEATURES:
        counts, total = freqs[name]
        p_global = df[name].map(counts).fillna(0).to_numpy(dtype=np.float64) / max(total, 1)
        p_global = np.where(p_global > 0, p_global, floor)
        seen = df[f"seen_{name}"].to_numpy(dtype=np.float64)
        p_user = (seen + alpha * p_global) / (prior + alpha)
        log_score += np.log(p_global) - np.log(p_user)
    p_attack = 1.0 / max(n_users, 1)
    p_legit = (prior + 1.0) / max(total_logins, 1)
    log_score += np.log(p_attack) - np.log(p_legit)
    return log_score
