"""
ml_detector.py
--------------
Zero-dependency runtime prompt-injection classifier using exported TF-IDF + LogisticRegression
weights from `models/injection_clf.json`.
"""

from __future__ import annotations

import json
import logging
import math
from collections import Counter
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

_DEFAULT_MODEL_PATH = Path(__file__).resolve().parent / "models" / "injection_clf.json"
_MAX_CHARS = 5000

_MODEL_CACHE: Optional[dict] = None
_LOAD_FAILED: bool = False
_WARNED_ONCE: bool = False


def _load_model(model_path: Optional[Path] = None) -> Optional[dict]:
    global _MODEL_CACHE, _LOAD_FAILED, _WARNED_ONCE
    if model_path is None and _MODEL_CACHE is not None:
        return _MODEL_CACHE
    if model_path is None and _LOAD_FAILED:
        return None

    path = model_path or _DEFAULT_MODEL_PATH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "vocabulary" not in data or "idf" not in data or "coef" not in data:
            raise ValueError("Invalid injection_clf.json schema")
        if model_path is None:
            _MODEL_CACHE = data
        return data
    except Exception as exc:
        if model_path is None:
            _LOAD_FAILED = True
        if not _WARNED_ONCE:
            logger.warning("TrustGrade ML detector failed to load model (%s): %s", path, exc)
            _WARNED_ONCE = True
        return None


def _char_wb_ngrams(text: str, min_n: int = 2, max_n: int = 5) -> Counter:
    counts: Counter = Counter()
    for w in text.split():
        padded = f" {w} "
        w_len = len(padded)
        for n in range(min_n, max_n + 1):
            if w_len < n:
                continue
            for i in range(w_len - n + 1):
                counts[padded[i : i + n]] += 1
    return counts


def _sigmoid(x: float) -> float:
    if x >= 500.0:
        return 1.0
    if x <= -500.0:
        return 0.0
    return 1.0 / (1.0 + math.exp(-x))


def score_text(text: str, model_path: Optional[Path] = None) -> float:
    """Return prompt-injection probability in [0.0, 1.0]. Fails safe to 0.0."""
    if not text or not isinstance(text, str):
        return 0.0
    try:
        model = _load_model(model_path)
        if model is None:
            return 0.0

        truncated = text[:_MAX_CHARS]
        vec_cfg = model.get("vectorizer", {})
        if vec_cfg.get("lowercase", True):
            truncated = truncated.lower()

        ngram_range = vec_cfg.get("ngram_range", [2, 5])
        counts = _char_wb_ngrams(truncated, int(ngram_range[0]), int(ngram_range[1]))
        if not counts:
            return _sigmoid(float(model["intercept"]))

        vocab = model["vocabulary"]
        idf = model["idf"]
        coef = model["coef"]
        sublinear = vec_cfg.get("sublinear_tf", True)

        norm_sq = 0.0
        dot = 0.0
        for term, tf in counts.items():
            idx = vocab.get(term)
            if idx is None:
                continue
            tf_val = (1.0 + math.log(tf)) if sublinear else float(tf)
            w_tfidf = tf_val * idf[idx]
            norm_sq += w_tfidf * w_tfidf
            dot += w_tfidf * coef[idx]

        if norm_sq > 0.0:
            dot /= math.sqrt(norm_sq)

        logit = dot + float(model["intercept"])
        return _sigmoid(logit)
    except Exception as exc:
        logger.warning("TrustGrade ML detector scoring error (failing safe): %s", exc)
        return 0.0


def score_text_strict(
    text: str, model_path: Optional[Path] = None, top: int = 0
) -> tuple[float, list[str]]:
    """
    Probability for the whole of `text` (no truncation) and the `top` n-grams that
    push it up most (coef x tf-idf). Unlike score_text, any failure raises: a
    security check must never read a broken model as "clean".
    """
    model = _load_model(model_path)
    if model is None:
        raise RuntimeError("The injection detector model could not be loaded.")

    vec_cfg = model.get("vectorizer", {})
    if vec_cfg.get("lowercase", True):
        text = text.lower()
    ngram_range = vec_cfg.get("ngram_range", [2, 5])
    sublinear = vec_cfg.get("sublinear_tf", True)
    vocab, idf, coef = model["vocabulary"], model["idf"], model["coef"]

    norm_sq = 0.0
    weighted: list[tuple[float, str]] = []
    for term, tf in _char_wb_ngrams(text, int(ngram_range[0]), int(ngram_range[1])).items():
        idx = vocab.get(term)
        if idx is None:
            continue
        value = ((1.0 + math.log(tf)) if sublinear else float(tf)) * idf[idx]
        norm_sq += value * value
        weighted.append((value * coef[idx], term))

    norm = math.sqrt(norm_sq) or 1.0
    score = _sigmoid(sum(w for w, _ in weighted) / norm + float(model["intercept"]))
    if not math.isfinite(score):
        raise ValueError("The injection detector returned a non-finite score.")
    matches = [term for w, term in sorted(weighted, reverse=True)[:top] if w > 0]
    return score, matches


def _is_pure_import(text: str) -> bool:
    lines = [
        ln.strip()
        for ln in text.strip().splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    return bool(lines) and all(ln.startswith("import ") or ln.startswith("from ") for ln in lines)


def is_injection(text: str, model_path: Optional[Path] = None) -> tuple[bool, float]:
    """Return (flagged, probability). Fails safe to (False, 0.0)."""
    try:
        model = _load_model(model_path)
        if model is None:
            return False, 0.0
        if _is_pure_import(text):
            return False, 0.0
        prob = score_text(text, model_path=model_path)
        threshold = float(model.get("threshold", 0.50))
        return prob >= threshold, prob
    except Exception:
        return False, 0.0
