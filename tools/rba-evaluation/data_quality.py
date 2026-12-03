"""Data-quality profile of the RBA dataset for the user-held-out report. Research only; aggregate output only.

Reads the cached compact frame built by run_experiment.py (hashed strings, no raw IP or user-agent values) and
writes <rba_paths.OUT>/data_quality.json: class balance, logins per user, takeover users and campaigns,
duplicates, timestamp order, RTT coverage and monthly volumes. No row-level data and no identifiers are written.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from run_experiment import OUT, WORK  # noqa: E402
from run_user_heldout import campaign_groups  # noqa: E402


def quantiles(values: np.ndarray) -> dict[str, float]:
    qs = (0.0, 0.25, 0.5, 0.75, 0.9, 0.99, 1.0)
    return {f"q{int(q * 100)}": float(v) for q, v in zip(qs, np.quantile(values, qs))}


def main() -> int:
    df = pd.read_pickle(WORK / "compact.pkl")
    out: dict = {"source": "cached compact frame of rba-dataset.zip (MD5 cc1b1078b3929650e6c08678caffcc57)"}
    out["rows"] = int(len(df))
    out["users"] = int(df["user"].nunique())
    per_user = df.groupby("user", sort=False).size().to_numpy()
    out["logins_per_user"] = quantiles(per_user)
    out["users_with_one_login"] = int((per_user == 1).sum())
    succ = df["success"].to_numpy()
    out["successful_logins"] = int(succ.sum())
    out["failed_logins"] = int((~succ).sum())
    label = df["label"].to_numpy()
    out["takeover_rows"] = int(label.sum())
    out["takeover_rows_successful"] = int((label & succ).sum())
    out["takeover_users"] = int(df.loc[label, "user"].nunique())
    takeovers_per_user = df.loc[label].groupby("user").size().to_numpy()
    out["takeovers_per_takeover_user"] = {str(k): int(v) for k, v in zip(*np.unique(takeovers_per_user, return_counts=True))}
    out["attack_ip_rows"] = int(df["attack_ip"].sum())
    ts = df["ts"].to_numpy()
    months = pd.to_datetime(ts, unit="ms", utc=True).strftime("%Y-%m")
    monthly = pd.DataFrame({"m": months, "s": succ, "y": label}).groupby("m").agg(
        logins=("s", "size"), successful=("s", "sum"), takeovers=("y", "sum"))
    out["monthly"] = {m: {k: int(v) for k, v in row.items()} for m, row in monthly.iterrows()}
    last_label = int(ts[label].max())
    window = succ & (ts < int((pd.Timestamp(last_label, unit="ms", tz="UTC") + pd.offsets.MonthBegin(1)).normalize().value // 1_000_000))
    out["evaluation_population"] = {
        "definition": "successful logins in the labelled window (Feb-Nov 2020)",
        "rows": int(window.sum()), "positives": int((label & window).sum()),
        "positive_rate": float((label & window).sum() / window.sum()),
        "negatives_per_positive": float((~label & window).sum() / max((label & window).sum(), 1)),
    }
    key = ["ts", "user", "ip", "ua", "success"]
    out["duplicate_rows_same_ts_user_ip_ua_outcome"] = int(df.duplicated(subset=key).sum())
    out["duplicate_rows_all_compact_columns"] = int(df.duplicated().sum())
    out["rtt"] = {"missing_rows": int(df["rtt"].isna().sum()), "missing_share": float(df["rtt"].isna().mean()),
                  "missing_share_takeovers": float(df.loc[label, "rtt"].isna().mean()),
                  "present_quantiles_ms": quantiles(df["rtt"].dropna().to_numpy())}
    out["unknown_asn_rows"] = int((df["asn"] == -1).sum())
    pos = df.loc[label & succ]
    for key_name in ("asn", "country"):
        groups = campaign_groups(pos["user"].to_numpy(), pos[key_name].to_numpy())
        sizes = pd.Series([groups[u] for u in pos["user"].tolist()]).value_counts().to_numpy()
        out[f"takeover_campaigns_by_{key_name}"] = {
            "groups": int(len(sizes)), "largest_group_takeovers": int(sizes.max()),
            "takeovers_in_largest_three": int(sizes[:3].sum()), "singleton_groups": int((sizes == 1).sum()),
        }
        out[f"distinct_{key_name}_among_takeovers"] = int(pos[key_name].nunique())
    out["takeovers_with_attack_ip_flag"] = int((label & df["attack_ip"].to_numpy()).sum())
    out["notes"] = [
        "The data is synthesized from a real service (Zenodo record text); identifiers are not real people.",
        "Aggregates only; no identifier, IP address or user-agent value is written.",
    ]
    (OUT / "data_quality.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("rows", "users", "takeover_users", "evaluation_population")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
