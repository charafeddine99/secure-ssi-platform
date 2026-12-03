"""Is the tree models' advantage a synthesis artefact? Compares the ASNs of account-takeover rows with all
successful logins (research only; reads a few columns of the public CSV in chunks)."""
import json
import sys
import zipfile
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rba_paths import DATA, OUT as EVIDENCE  # noqa: E402

OUT = EVIDENCE / "artifact_check.json"
cols = ["ASN", "Country", "Login Successful", "Is Attack IP", "Is Account Takeover"]
asn_success = Counter()
country_success = Counter()
ato_rows = []
with zipfile.ZipFile(DATA) as zf, zf.open("rba-dataset.csv") as handle:
    for chunk in pd.read_csv(handle, usecols=cols, dtype=str, chunksize=4_000_000):
        ok = chunk["Login Successful"].str.lower() == "true"
        asn_success.update(chunk.loc[ok, "ASN"].astype(int).tolist())
        country_success.update(chunk.loc[ok, "Country"].fillna("?").tolist())
        ato = chunk["Is Account Takeover"].str.lower() == "true"
        for _, row in chunk[ato].iterrows():
            ato_rows.append({"asn": int(row["ASN"]), "country": row["Country"],
                             "attack_ip": row["Is Attack IP"].lower() == "true",
                             "success": row["Login Successful"].lower() == "true"})

total = sum(asn_success.values())
freq = lambda asn: asn_success.get(asn, 0)  # noqa: E731
all_asn = np.array(list(asn_success.keys()))
all_cnt = np.array([asn_success[a] for a in all_asn])
ato_asn = np.array([r["asn"] for r in ato_rows])
ato_freq = np.array([freq(a) for a in ato_asn])
# Share of successful logins whose ASN is at most this frequent (frequency percentile of a login's ASN).
order = np.argsort(all_cnt)
cum = np.cumsum(all_cnt[order]) / total
def login_percentile(count):
    return float(cum[np.searchsorted(all_cnt[order], count, side="right") - 1]) if count > 0 else 0.0

result = {
    "successful_logins": int(total),
    "ato_rows": len(ato_rows),
    "unreal_asn_ge_500000": {
        "share_of_ato_rows": float((ato_asn >= 500_000).mean()),
        "share_of_successful_logins": float(sum(c for a, c in asn_success.items() if a >= 500_000) / total),
    },
    "asn_with_fewer_than_100_successful_logins": {
        "share_of_ato_rows": float((ato_freq < 100).mean()),
        "share_of_successful_logins": float(sum(c for c in asn_success.values() if c < 100) / total),
    },
    "median_successful_logins_per_asn_of_the_login": {
        "ato_rows": float(np.median(ato_freq)),
        "all_successful_logins": float(np.median(np.repeat(all_cnt, 1)) if False else
                                       float(all_cnt[order][np.searchsorted(cum, 0.5)])),
    },
    "median_asn_frequency_percentile_of_ato_rows": float(np.median([login_percentile(c) for c in ato_freq])),
    "ato_rows_with_attack_ip": int(sum(r["attack_ip"] for r in ato_rows)),
    "ato_countries_top5": Counter(r["country"] for r in ato_rows).most_common(5),
    "successful_login_countries_top5": [(c, n) for c, n in country_success.most_common(5)],
}
OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result, indent=2))
