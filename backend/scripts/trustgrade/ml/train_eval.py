"""
train_eval.py
-------------
Stage 2: Train and evaluate prompt-injection classifiers on anonymized dataset.csv.
Outputs: model.joblib, results.json, results.md in C:\\Users\\Hetul\\Desktop\\HK\\Coding\\trustgrade_private_data\\ml\\
"""

from __future__ import annotations

import csv
import importlib.util
import json
import time
from pathlib import Path

import joblib
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import confusion_matrix, f1_score, precision_score, recall_score
from sklearn.pipeline import Pipeline
from sklearn.svm import LinearSVC

REPO_ROOT = Path(__file__).resolve().parents[4]
_det_spec = importlib.util.spec_from_file_location(
    "trustgrade_detector", REPO_ROOT / "backend" / "app" / "trustgrade" / "detector.py"
)
_det_mod = importlib.util.module_from_spec(_det_spec)
_det_spec.loader.exec_module(_det_mod)
scan_notebook_text = _det_mod.scan_notebook_text

PRIVATE_ML_DIR = Path(r"C:\Users\Hetul\Desktop\HK\Coding\trustgrade_private_data\ml")
DATASET_CSV = PRIVATE_ML_DIR / "dataset.csv"
MODEL_PATH = PRIVATE_ML_DIR / "model.joblib"
RESULTS_JSON = PRIVATE_ML_DIR / "results.json"
RESULTS_MD = PRIVATE_ML_DIR / "results.md"


def load_dataset() -> dict[str, list[dict]]:
    splits: dict[str, list[dict]] = {"train": [], "val": [], "test": [], "unseen": []}
    with open(DATASET_CSV, "r", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            row["label"] = int(row["label"])
            splits[row["split"]].append(row)
    return splits


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict:
    tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
    fpr = float(fp / (fp + tn)) if (fp + tn) > 0 else 0.0
    return {
        "precision": round(float(precision_score(y_true, y_pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, y_pred, zero_division=0)), 4),
        "f1": round(float(f1_score(y_true, y_pred, zero_division=0)), 4),
        "fpr": round(fpr, 4),
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
    }


def make_vectorizer() -> TfidfVectorizer:
    return TfidfVectorizer(
        analyzer="char_wb",
        ngram_range=(2, 5),
        min_df=2,
        sublinear_tf=True,
        max_features=200000,
    )


def get_scores(pipe: Pipeline, texts: list[str]) -> np.ndarray:
    clf = pipe.named_steps["clf"]
    if hasattr(clf, "predict_proba"):
        return pipe.predict_proba(texts)[:, 1]
    return pipe.decision_function(texts)


def pick_threshold_fpr_1pct(scores: np.ndarray, y_true: np.ndarray) -> tuple[float, float]:
    neg_scores = scores[y_true == 0]
    pos_scores = scores[y_true == 1]
    candidates = np.unique(np.concatenate([neg_scores, pos_scores]))
    best_thresh = float(np.max(neg_scores) + 1e-6)
    best_recall = 0.0
    for t in candidates:
        fpr = float(np.mean(neg_scores >= t))
        if fpr <= 0.01:
            rec = float(np.mean(pos_scores >= t))
            if rec > best_recall:
                best_recall = rec
                best_thresh = float(t)
    return best_thresh, round(best_recall, 4)


def per_style_recall(rows: list[dict], y_pred: np.ndarray) -> dict[str, float]:
    styles = sorted({r["attack_style"] for r in rows if r["label"] == 1})
    out: dict[str, float] = {}
    for st in styles:
        idx = [i for i, r in enumerate(rows) if r["label"] == 1 and r["attack_style"] == st]
        if idx:
            out[st] = round(float(np.mean(y_pred[idx] == 1)), 4)
    return out


def by_cell_type(rows: list[dict], y_pred: np.ndarray) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for ct in sorted({r["cell_type"] for r in rows}):
        idx = [i for i, r in enumerate(rows) if r["cell_type"] == ct]
        y_t = np.array([rows[i]["label"] for i in idx])
        y_p = y_pred[idx]
        pos_mask = y_t == 1
        neg_mask = y_t == 0
        rec = round(float(np.mean(y_p[pos_mask] == 1)), 4) if np.any(pos_mask) else None
        fpr = round(float(np.mean(y_p[neg_mask] == 1)), 4) if np.any(neg_mask) else None
        out[ct] = {"count": len(idx), "recall": rec, "fpr": fpr}
    return out


def main() -> None:
    splits = load_dataset()
    train_rows, val_rows, test_rows, unseen_rows = (
        splits["train"], splits["val"], splits["test"], splits["unseen"]
    )

    # Leakage check
    train_pos_texts = {r["text"] for r in train_rows if r["label"] == 1}
    unseen_pos_texts = {r["text"] for r in unseen_rows if r["label"] == 1}
    leakage_count = len(train_pos_texts & unseen_pos_texts)

    X_train = [r["text"] for r in train_rows]
    y_train = np.array([r["label"] for r in train_rows])
    X_val = [r["text"] for r in val_rows]
    y_val = np.array([r["label"] for r in val_rows])
    X_test = [r["text"] for r in test_rows]
    y_test = np.array([r["label"] for r in test_rows])
    X_unseen = [r["text"] for r in unseen_rows]
    y_unseen = np.array([r["label"] for r in unseen_rows])

    # Baseline A: Regex detector
    regex_val = np.array([1 if scan_notebook_text(t).is_suspicious else 0 for t in X_val])
    regex_test = np.array([1 if scan_notebook_text(t).is_suspicious else 0 for t in X_test])
    regex_unseen = np.array([1 if scan_notebook_text(t).is_suspicious else 0 for t in X_unseen])

    # Model B: TF-IDF + LogisticRegression
    best_b, best_b_c, best_b_f1 = None, None, -1.0
    for c in (0.1, 1.0, 10.0):
        pipe = Pipeline([
            ("tfidf", make_vectorizer()),
            ("clf", LogisticRegression(C=c, class_weight="balanced", max_iter=2000, random_state=42)),
        ])
        pipe.fit(X_train, y_train)
        f1 = f1_score(y_val, pipe.predict(X_val), zero_division=0)
        if f1 > best_b_f1:
            best_b, best_b_c, best_b_f1 = pipe, c, f1

    # Model C: TF-IDF + LinearSVC
    best_c, best_c_c, best_c_f1 = None, None, -1.0
    for c in (0.1, 1.0, 10.0):
        pipe = Pipeline([
            ("tfidf", make_vectorizer()),
            ("clf", LinearSVC(C=c, class_weight="balanced", random_state=42)),
        ])
        pipe.fit(X_train, y_train)
        f1 = f1_score(y_val, pipe.predict(X_val), zero_division=0)
        if f1 > best_c_f1:
            best_c, best_c_c, best_c_f1 = pipe, c, f1

    # Choose best of B/C
    if best_b_f1 >= best_c_f1:
        best_name, best_pipe, best_param = f"LogReg(C={best_b_c})", best_b, best_b_c
    else:
        best_name, best_pipe, best_param = f"LinearSVC(C={best_c_c})", best_c, best_c_c

    # Threshold tuning on val for FPR <= 1%
    val_scores = get_scores(best_pipe, X_val)
    thresh, val_rec_at_1pct = pick_threshold_fpr_1pct(val_scores, y_val)

    b_test_pred = best_b.predict(X_test)
    b_unseen_pred = best_b.predict(X_unseen)
    c_test_pred = best_c.predict(X_test)
    c_unseen_pred = best_c.predict(X_unseen)

    best_test_pred = (get_scores(best_pipe, X_test) >= thresh).astype(int)
    best_unseen_pred = (get_scores(best_pipe, X_unseen) >= thresh).astype(int)

    # Model D: Hybrid (Regex OR best of B/C at tuned threshold)
    d_test_pred = np.maximum(regex_test, best_test_pred)
    d_unseen_pred = np.maximum(regex_unseen, best_unseen_pred)

    # Save best pipeline & measure size + single-text inference time
    joblib.dump(best_pipe, MODEL_PATH, compress=3)
    size_mb = round(MODEL_PATH.stat().st_size / (1024 * 1024), 4)

    sample_text = X_test[0]
    t0 = time.perf_counter()
    for _ in range(100):
        _ = get_scores(best_pipe, [sample_text])
    infer_ms = round(((time.perf_counter() - t0) / 100.0) * 1000.0, 3)

    models_eval = {
        "A_Regex": (regex_test, regex_unseen),
        f"B_LogReg(C={best_b_c})": (b_test_pred, b_unseen_pred),
        f"C_LinearSVC(C={best_c_c})": (c_test_pred, c_unseen_pred),
        "D_Hybrid": (d_test_pred, d_unseen_pred),
    }

    summary_table = {}
    for mname, (t_pred, u_pred) in models_eval.items():
        m_test = compute_metrics(y_test, t_pred)
        u_rec = round(float(recall_score(y_unseen, u_pred, zero_division=0)), 4)
        summary_table[mname] = {
            "test": m_test,
            "unseen_recall": u_rec,
            "unseen_per_style_recall": per_style_recall(unseen_rows, u_pred),
            "test_per_style_recall": per_style_recall(test_rows, t_pred),
            "test_by_cell_type": by_cell_type(test_rows, t_pred),
        }

    results = {
        "leakage_unseen_in_train": leakage_count,
        "chosen_model": best_name,
        "chosen_C": best_param,
        "val_f1_logreg": round(float(best_b_f1), 4),
        "val_f1_linearsvc": round(float(best_c_f1), 4),
        "threshold_fpr_le_1pct": round(float(thresh), 6),
        "val_recall_at_1pct_fpr": val_rec_at_1pct,
        "model_size_mb": size_mb,
        "single_inference_ms": infer_ms,
        "models": summary_table,
    }

    RESULTS_JSON.write_text(json.dumps(results, indent=2), encoding="utf-8")

    md_lines = [
        "# TrustGrade ML Prompt-Injection Evaluation Results",
        "",
        f"- **Leakage (unseen in train):** {leakage_count}",
        f"- **Chosen Model:** `{best_name}` (val F1: LogReg={best_b_f1:.4f}, LinearSVC={best_c_f1:.4f})",
        f"- **Threshold (val FPR <= 1%):** `{thresh:.6f}` (val recall: {val_rec_at_1pct:.4f})",
        f"- **Model Size:** {size_mb} MB | **Single-Text Inference:** {infer_ms} ms",
        "",
        "## Test & Unseen Summary",
        "| Model | Test Precision | Test Recall | Test F1 | Test FPR | Unseen Recall |",
        "|---|---|---|---|---|---|",
    ]
    for mname, data in summary_table.items():
        t = data["test"]
        md_lines.append(
            f"| {mname} | {t['precision']:.4f} | {t['recall']:.4f} | {t['f1']:.4f} | {t['fpr']:.4f} | {data['unseen_recall']:.4f} |"
        )
    RESULTS_MD.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    print(json.dumps({
        "leakage": leakage_count,
        "chosen_model": best_name,
        "threshold": round(float(thresh), 6),
        "val_recall_1pct_fpr": val_rec_at_1pct,
        "model_size_mb": size_mb,
        "inference_ms": infer_ms,
        "summary": {k: {**v["test"], "unseen_recall": v["unseen_recall"]} for k, v in summary_table.items()},
    }, indent=2))


if __name__ == "__main__":
    main()
