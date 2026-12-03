r"""Where the offline RBA evaluation reads data and writes results. Research only.

The data set, its cache and trained model files never go into the repository. Override with environment variables:

- RBA_DATA_ROOT     base folder for data and cache (default C:\ssi-research-data)
- RBA_DATASET       the downloaded rba-dataset.zip (default <RBA_DATA_ROOT>/rba-dataset/rba-dataset.zip)
- RBA_WORK_DIR      cache and model files (default <RBA_DATA_ROOT>/rba-work)
- RBA_EVIDENCE_DIR  aggregate result files (default research/security-enhancements/evidence/rba_ml, a local
                    folder that is never committed)
"""
from __future__ import annotations

import os
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = Path(os.environ.get("RBA_DATA_ROOT", r"C:\ssi-research-data"))
DATA = Path(os.environ.get("RBA_DATASET", DATA_ROOT / "rba-dataset" / "rba-dataset.zip"))
WORK = Path(os.environ.get("RBA_WORK_DIR", DATA_ROOT / "rba-work"))
OUT = Path(os.environ.get("RBA_EVIDENCE_DIR",
                          REPOSITORY_ROOT / "research" / "security-enhancements" / "evidence" / "rba_ml"))
