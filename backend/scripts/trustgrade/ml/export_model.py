"""
export_model.py
---------------
Exports trained sklearn TF-IDF + LogisticRegression pipeline to a pure-JSON
artifact for zero-dependency runtime inference in ml_detector.py.
"""

from __future__ import annotations

import json
from pathlib import Path

import joblib
import numpy as np

PRIVATE_ML_DIR = Path(r"C:\Users\Hetul\Desktop\HK\Coding\trustgrade_private_data\ml")
MODEL_PATH = PRIVATE_ML_DIR / "model.joblib"
RESULTS_JSON = PRIVATE_ML_DIR / "results.json"

REPO_ROOT = Path(__file__).resolve().parents[4]
OUT_JSON = REPO_ROOT / "backend" / "app" / "trustgrade" / "models" / "injection_clf.json"


def main() -> None:
    pipe = joblib.load(MODEL_PATH)
    vec = pipe.named_steps["tfidf"]
    clf = pipe.named_steps["clf"]

    # Tuned notebook-level policy threshold (val notebook FPR = 0.0000 <= 2%)
    threshold = 0.50

    coef = clf.coef_[0]
    idf = vec.idf_
    vocab = vec.vocabulary_

    # Keep only non-zero coef features
    kept = []
    for term, idx in vocab.items():
        w = float(coef[idx])
        if w != 0.0:
            kept.append((term, float(idf[idx]), w))

    # Sort deterministically by term
    kept.sort(key=lambda x: x[0])

    def build_payload(items: list[tuple[str, float, float]]) -> dict:
        new_vocab = {term: i for i, (term, _, _) in enumerate(items)}
        new_idf = [round(idf_v, 10) for _, idf_v, _ in items]
        new_coef = [round(w_v, 10) for _, _, w_v in items]
        return {
            "threshold": threshold,
            "intercept": float(clf.intercept_[0]),
            "vectorizer": {
                "lowercase": bool(vec.lowercase),
                "analyzer": vec.analyzer,
                "ngram_range": list(vec.ngram_range),
                "sublinear_tf": bool(vec.sublinear_tf),
                "norm": vec.norm,
            },
            "vocabulary": new_vocab,
            "idf": new_idf,
            "coef": new_coef,
        }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    payload = build_payload(kept)
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)

    # If > 5 MB, prune smallest |coef| features
    max_bytes = 5 * 1024 * 1024
    if len(raw.encode("utf-8")) > max_bytes:
        kept.sort(key=lambda x: abs(x[2]), reverse=True)
        # Keep top 60% and re-check
        kept = sorted(kept[: int(len(kept) * 0.6)], key=lambda x: x[0])
        payload = build_payload(kept)
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)

    OUT_JSON.write_text(raw, encoding="utf-8")
    size_mb = OUT_JSON.stat().st_size / (1024 * 1024)
    print(f"exported_features={len(kept)} size_mb={size_mb:.4f}")


if __name__ == "__main__":
    main()
