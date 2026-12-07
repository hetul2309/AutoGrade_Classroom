"""
check_parity.py
---------------
Verifies parity between sklearn's predict_proba and pure-Python ml_detector.score_text
on val + test + unseen splits of dataset.csv.
"""

from __future__ import annotations

import csv
import importlib.util
from pathlib import Path

import joblib
import numpy as np

PRIVATE_ML_DIR = Path(r"C:\Users\Hetul\Desktop\HK\Coding\trustgrade_private_data\ml")
DATASET_CSV = PRIVATE_ML_DIR / "dataset.csv"
MODEL_PATH = PRIVATE_ML_DIR / "model.joblib"

REPO_ROOT = Path(__file__).resolve().parents[4]
_ml_spec = importlib.util.spec_from_file_location(
    "trustgrade_ml_detector", REPO_ROOT / "backend" / "app" / "trustgrade" / "ml_detector.py"
)
_ml_mod = importlib.util.module_from_spec(_ml_spec)
_ml_spec.loader.exec_module(_ml_mod)
score_text = _ml_mod.score_text


def main() -> None:
    pipe = joblib.load(MODEL_PATH)
    texts: list[str] = []
    with open(DATASET_CSV, "r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["split"] in ("val", "test", "unseen"):
                texts.append(row["text"][:5000])

    sk_probs = pipe.predict_proba(texts)[:, 1]
    py_probs = np.array([score_text(t) for t in texts])

    diffs = np.abs(sk_probs - py_probs)
    max_diff = float(np.max(diffs))
    mean_diff = float(np.mean(diffs))

    thresh = 0.332958
    label_match = float(np.mean((sk_probs >= thresh) == (py_probs >= thresh)))
    print(f"rows={len(texts)} max_abs_diff={max_diff:.2e} mean_abs_diff={mean_diff:.2e} label_match={label_match:.6f}")


if __name__ == "__main__":
    main()
