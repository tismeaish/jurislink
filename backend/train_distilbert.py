"""Fine-tune DistilBERT on the legal-case training data in MongoDB.

Steps
-----
1. Load the labelled descriptions from ``case_training_data_temp`` and the
   category definitions from ``legal_categories_temp`` (same data and the same
   keyword augmentation the TF-IDF model uses, so the comparison is fair).
2. Grouped 5-fold cross-validation (``app/services/evaluation.py``): train on 4
   folds, predict the 5th. Templated near-duplicates never cross folds.
3. Fit a calibration temperature on the out-of-fold logits, so the softmax
   output can be shown to users as a confidence score.
4. Train the final model on all data, score it on the hand-written regression
   suite, and save it (model + tokenizer + ``jurislink_meta.json``).

Usage (from ``backend``, virtualenv active, ``pip install -r requirements-ml.txt``):

    python train_distilbert.py              # CV + final model (~15 min on CPU)
    python train_distilbert.py --skip-cv    # final model only (~3 min)

Then set ``CLASSIFIER_BACKEND=distilbert`` in ``backend/.env`` and restart the API.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

import numpy as np

from app.config import settings
from app.database import close, connect
from app.services import classification, evaluation
from app.services.transformer_classifier import MAX_LENGTH, META_FILE

BASE_MODEL = "distilbert-base-uncased"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Fine-tune DistilBERT for JurisLink.")
    p.add_argument("--base-model", default=BASE_MODEL)
    p.add_argument("--epochs", type=int, default=8)
    p.add_argument("--lr", type=float, default=5e-5)
    p.add_argument("--batch-size", type=int, default=16)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--skip-cv", action="store_true", help="skip cross-validation")
    p.add_argument("--out", default=settings.DISTILBERT_MODEL_DIR)
    return p.parse_args()


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------
def augmentation_examples(cat_defs) -> Tuple[List[str], List[str]]:
    """Category name/description/keywords as extra labelled examples
    (mirrors ``classification.augment_dataset`` but keeps raw text)."""
    texts, labels = [], []
    for cid, d in cat_defs.items():
        texts.append(". ".join([d["name"], d["description"]] + d["keywords"]))
        labels.append(cid)
        for kw in d["keywords"]:
            texts.append(kw)
            labels.append(cid)
    return texts, labels


# --------------------------------------------------------------------------
# Training
# --------------------------------------------------------------------------
def fine_tune(args, texts: Sequence[str], labels: Sequence[str], classes: List[str], out_dir: str):
    """Fine-tune ``args.base_model`` and return (model, tokenizer)."""
    from datasets import Dataset
    from transformers import (
        AutoModelForSequenceClassification,
        AutoTokenizer,
        DataCollatorWithPadding,
        Trainer,
        TrainingArguments,
        set_seed,
    )

    set_seed(args.seed)
    label2id = {c: i for i, c in enumerate(classes)}
    tokenizer = AutoTokenizer.from_pretrained(args.base_model)
    model = AutoModelForSequenceClassification.from_pretrained(
        args.base_model,
        num_labels=len(classes),
        id2label={i: c for c, i in label2id.items()},
        label2id=label2id,
    )

    ds = Dataset.from_dict({"text": list(texts), "label": [label2id[l] for l in labels]})
    ds = ds.map(
        lambda b: tokenizer(b["text"], truncation=True, max_length=MAX_LENGTH),
        batched=True,
        remove_columns=["text"],
    )

    training_args = TrainingArguments(
        output_dir=out_dir,
        num_train_epochs=args.epochs,
        learning_rate=args.lr,
        per_device_train_batch_size=args.batch_size,
        weight_decay=0.01,
        warmup_steps=0.1,  # float < 1 = fraction of total steps (transformers >= 5)
        lr_scheduler_type="linear",
        logging_steps=20,
        save_strategy="no",
        report_to="none",
        seed=args.seed,
        disable_tqdm=True,
    )
    trainer = Trainer(
        model=model,
        args=training_args,
        train_dataset=ds,
        data_collator=DataCollatorWithPadding(tokenizer),
    )
    trainer.train()
    model.eval()
    return model, tokenizer


def predict_logits(model, tokenizer, texts: Sequence[str]) -> np.ndarray:
    import torch

    out = []
    with torch.no_grad():
        for i in range(0, len(texts), 32):
            enc = tokenizer(
                list(texts[i : i + 32]),
                truncation=True,
                max_length=MAX_LENGTH,
                padding=True,
                return_tensors="pt",
            )
            out.append(model(**enc).logits.numpy())
    return np.concatenate(out)


# --------------------------------------------------------------------------
# Calibration + scoring
# --------------------------------------------------------------------------
def softmax(logits: np.ndarray, temperature: float = 1.0) -> np.ndarray:
    z = logits / temperature
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


def fit_temperature(logits: np.ndarray, y: np.ndarray) -> float:
    """Temperature that minimises negative log-likelihood (grid search)."""
    best_t, best_nll = 1.0, math.inf
    for t in np.arange(0.25, 10.01, 0.05):
        p = softmax(logits, t)[np.arange(len(y)), y]
        nll = -np.log(np.clip(p, 1e-12, None)).mean()
        if nll < best_nll:
            best_t, best_nll = float(t), nll
    return round(best_t, 2)


def expected_calibration_error(probs: np.ndarray, y: np.ndarray, bins: int = 10) -> float:
    """How far the confidence is from the real accuracy (0 = perfect)."""
    conf = probs.max(axis=1)
    correct = probs.argmax(axis=1) == y
    ece = 0.0
    for lo in np.linspace(0, 1, bins, endpoint=False):
        mask = (conf > lo) & (conf <= lo + 1 / bins)
        if mask.any():
            ece += mask.mean() * abs(correct[mask].mean() - conf[mask].mean())
    return round(float(ece), 4)


def decide(probs_row: np.ndarray, raw_text: str, classes, phrases, hybrid: bool) -> str:
    proba_map = {c: float(probs_row[i]) for i, c in enumerate(classes)}
    if hybrid:
        cleaned = classification.clean_text(raw_text)
        proba_map = classification.combine_scores(
            proba_map, classification.keyword_scores(cleaned, classes, phrases)
        )
    return max(proba_map, key=proba_map.get)


# --------------------------------------------------------------------------
def main() -> int:
    args = parse_args()
    try:
        connect()
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: could not connect to MongoDB: {exc}")
        return 1

    raw_texts, labels = classification.load_training_records()
    cat_defs = classification.load_category_defs()
    close()
    if not raw_texts or not cat_defs:
        print("ERROR: no training data / categories. Run import_dataset.py first.")
        return 1

    classes = sorted(set(labels))
    phrases = classification.build_category_phrases(cat_defs)
    aug_texts, aug_labels = augmentation_examples(cat_defs)
    groups = [evaluation.core_group(classification.clean_text(t)) for t in raw_texts]
    print(f"Data: {len(raw_texts)} examples, {len(classes)} categories, "
          f"{len(set(groups))} distinct core sentences, +{len(aug_texts)} augmentation examples")

    work_dir = tempfile.mkdtemp(prefix="jurislink-distilbert-")
    cv_metrics: Dict[str, Dict[str, float]] = {}
    temperature = 1.0
    try:
        # ---- 1. grouped cross-validation -------------------------------
        if not args.skip_cv:
            oof_logits = np.zeros((len(raw_texts), len(classes)), dtype=np.float32)
            for fold, (tr, te) in enumerate(evaluation.group_kfold(labels, groups), 1):
                print(f"\n--- fold {fold}/{evaluation.CV_FOLDS}: train={len(tr)} test={len(te)}")
                model, tok = fine_tune(
                    args,
                    [raw_texts[i] for i in tr] + aug_texts,
                    [labels[i] for i in tr] + aug_labels,
                    classes,
                    work_dir,
                )
                oof_logits[te] = predict_logits(model, tok, [raw_texts[i] for i in te])

            y = np.array([classes.index(l) for l in labels])
            temperature = fit_temperature(oof_logits, y)
            raw_probs = softmax(oof_logits)
            cal_probs = softmax(oof_logits, temperature)
            for name, hybrid in (("model_only", False), ("hybrid", True)):
                preds = [decide(cal_probs[i], raw_texts[i], classes, phrases, hybrid)
                         for i in range(len(raw_texts))]
                cv_metrics[name] = evaluation.metrics(labels, preds)
            cv_metrics["calibration"] = {
                "temperature": temperature,
                "ece_before": expected_calibration_error(raw_probs, y),
                "ece_after": expected_calibration_error(cal_probs, y),
            }
            print("\nCross-validation:", json.dumps(cv_metrics, indent=2))

        # ---- 2. final model on all data --------------------------------
        print("\n--- final model on all data")
        model, tok = fine_tune(args, list(raw_texts) + aug_texts, list(labels) + aug_labels,
                               classes, work_dir)

        # ---- 3. regression suite (unseen, hand-written) ----------------
        reg_texts = [t for t, _ in evaluation.REGRESSION_SUITE]
        reg_true = [c for _, c in evaluation.REGRESSION_SUITE]
        reg_probs = softmax(predict_logits(model, tok, reg_texts), temperature)
        regression = {}
        for name, hybrid in (("model_only", False), ("hybrid", True)):
            preds = [decide(reg_probs[i], reg_texts[i], classes, phrases, hybrid)
                     for i in range(len(reg_texts))]
            regression[name] = round(sum(p == t for p, t in zip(preds, reg_true)) / len(reg_true), 4)
            if hybrid:
                for text, exp, got, row in zip(reg_texts, reg_true, preds, reg_probs):
                    mark = "OK  " if exp == got else "FAIL"
                    print(f"  [{mark}] {text[:58]:58s} exp={exp:6s} got={got:6s} "
                          f"p={row[classes.index(got)]:.2f}")
        print("Regression accuracy:", regression)

        # ---- 4. save ---------------------------------------------------
        out = Path(args.out)
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        model.save_pretrained(out)
        tok.save_pretrained(out)
        meta = {
            "base_model": args.base_model,
            "classes": classes,
            "temperature": temperature,
            "cv_metrics": cv_metrics or None,
            "regression_accuracy": regression,
            "hyperparameters": {
                "epochs": args.epochs, "lr": args.lr,
                "batch_size": args.batch_size, "max_length": MAX_LENGTH, "seed": args.seed,
            },
            "training_examples": len(raw_texts),
            "augmentation_examples": len(aug_texts),
            "trained_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        }
        (out / META_FILE).write_text(json.dumps(meta, indent=2), encoding="utf-8")
        print(f"\nSaved model to {out}")
        print("Enable it with CLASSIFIER_BACKEND=distilbert in backend/.env, then restart the API.")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
