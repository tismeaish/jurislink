"""Compare the classifiers honestly, on the same folds and the same test sentences.

* TF-IDF baseline: word TF-IDF + LogisticRegression, no augmentation.
* TF-IDF hybrid (the app default): word+char TF-IDF, category augmentation,
  keyword scoring.
* DistilBERT: read from the model saved by ``train_distilbert.py`` (its
  cross-validation uses the same grouped folds; see ``evaluation.py``).

Usage (from ``backend``, virtualenv active):  python evaluate_model.py
"""
from __future__ import annotations

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression

from app.database import close, connect
from app.services import classification, evaluation, transformer_classifier


def baseline_cv(texts, labels):
    classes = sorted(set(labels))
    groups = [evaluation.core_group(t) for t in texts]
    y_true, y_pred = [], []
    for tr, te in evaluation.group_kfold(labels, groups):
        vec = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, max_df=0.9)
        X = vec.fit_transform([texts[i] for i in tr])
        model = LogisticRegression(C=1.5, max_iter=3000, random_state=42)
        model.fit(X, [labels[i] for i in tr])
        y_pred.extend(model.predict(vec.transform([texts[i] for i in te])))
        y_true.extend(labels[i] for i in te)
    return evaluation.metrics(y_true, y_pred)


def regression_tfidf():
    correct = 0
    for text, expected in evaluation.REGRESSION_SUITE:
        correct += classification.predict(text)["category_id"] == expected
    return round(correct / len(evaluation.REGRESSION_SUITE), 4)


def main() -> int:
    connect()
    texts, labels, malformed, total = classification.load_training_data()
    cat_defs = classification.load_category_defs()
    groups = [evaluation.core_group(t) for t in texts]
    print(f"Data: {total} examples, {malformed} malformed, {len(set(labels))} categories, "
          f"{len(set(groups))} distinct core sentences")

    rows = [
        ("TF-IDF baseline", baseline_cv(texts, labels), None),
        ("TF-IDF hybrid (default)",
         classification.cross_validate_tfidf(texts, labels, cat_defs, hybrid=True),
         None),
    ]
    classification.train(force=True)
    # Force the TF-IDF backend for its regression score.
    from app.config import settings
    configured = settings.CLASSIFIER_BACKEND
    settings.CLASSIFIER_BACKEND = "tfidf"
    rows[1] = (rows[1][0], rows[1][1], regression_tfidf())
    settings.CLASSIFIER_BACKEND = configured

    meta = transformer_classifier.read_meta()
    if meta:
        cv = meta.get("cv_metrics") or {}
        reg = meta.get("regression_accuracy") or {}
        rows.append(("DistilBERT (model only)", cv.get("model_only", {}), reg.get("model_only")))
        rows.append(("DistilBERT hybrid", cv.get("hybrid", {}), reg.get("hybrid")))
    else:
        print("(No DistilBERT model found - run train_distilbert.py to include it.)")

    print("\nGrouped 5-fold CV (templated duplicates never cross folds) + "
          f"{len(evaluation.REGRESSION_SUITE)} hand-written sentences:\n")
    print(f"{'model':28s} {'accuracy':>9s} {'macro_f1':>9s} {'regression':>11s}")
    for name, m, reg in rows:
        acc = m.get("accuracy", float("nan")) if m else float("nan")
        f1 = m.get("macro_f1", float("nan")) if m else float("nan")
        reg_s = f"{reg:.1%}" if isinstance(reg, (int, float)) else "-"
        print(f"{name:28s} {acc:9.3f} {f1:9.3f} {reg_s:>11s}")
    if meta and (meta.get("cv_metrics") or {}).get("calibration"):
        print("\nDistilBERT calibration:", meta["cv_metrics"]["calibration"])

    close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
