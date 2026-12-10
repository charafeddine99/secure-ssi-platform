"""Do the test-period account takeovers share networks with the training-period ones (campaign persistence)?
Research only; reads the ATO rows of the public CSV."""
import json
import sys
import zipfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from rba_paths import DATA, OUT as EVIDENCE  # noqa: E402

OUT = EVIDENCE / "campaign_check.json"
rows = []
with zipfile.ZipFile(DATA) as zf, zf.open("rba-dataset.csv") as handle:
    for chunk in pd.read_csv(handle, usecols=["Login Timestamp", "User ID", "ASN", "Country", "Is Account Takeover"],
                             dtype=str, chunksize=4_000_000):
        rows.append(chunk[chunk["Is Account Takeover"].str.lower() == "true"])
ato = pd.concat(rows)
ato["ts"] = pd.to_datetime(ato["Login Timestamp"], utc=True)
period = pd.cut(ato["ts"], [pd.Timestamp("2020-01-01", tz="UTC"), pd.Timestamp("2020-08-01", tz="UTC"),
                             pd.Timestamp("2020-10-01", tz="UTC"), pd.Timestamp("2020-12-01", tz="UTC")],
                labels=["train", "validation", "test"], right=False)
ato["period"] = period.astype(str)
train_asn = set(ato.loc[ato["period"] == "train", "ASN"])
train_users = set(ato.loc[ato["period"] == "train", "User ID"])
result = {}
for name in ("validation", "test"):
    part = ato[ato["period"] == name]
    result[name] = {
        "ato_rows": int(len(part)),
        "rows_whose_asn_also_had_ato_in_train": int(part["ASN"].isin(train_asn).sum()),
        "rows_of_users_with_ato_in_train": int(part["User ID"].isin(train_users).sum()),
        "countries": part["Country"].value_counts().head(5).to_dict(),
    }
result["train_ato_countries"] = ato.loc[ato["period"] == "train", "Country"].value_counts().head(5).to_dict()
OUT.write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result, indent=2))
