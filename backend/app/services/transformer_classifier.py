"""DistilBERT inference for the legal-case classifier.

The model is trained offline by ``backend/train_distilbert.py`` and saved to
``settings.DISTILBERT_MODEL_DIR`` with:

* the Hugging Face model + tokenizer files (``save_pretrained``),
* ``jurislink_meta.json``: label order, calibration temperature, metrics.

torch/transformers are imported lazily, so the API still starts (with the
TF-IDF backend) on machines that only installed ``requirements.txt``.
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config import settings

logger = logging.getLogger("jurislink.distilbert")

META_FILE = "jurislink_meta.json"
MAX_LENGTH = 64  # descriptions are short (<= ~30 words); 64 tokens is ample

_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {}


class TransformerUnavailable(RuntimeError):
    """The DistilBERT backend cannot be used (missing deps or model)."""


def model_dir() -> Path:
    return Path(settings.DISTILBERT_MODEL_DIR)


def read_meta() -> Optional[Dict[str, Any]]:
    path = model_dir() / META_FILE
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def info() -> Dict[str, Any]:
    """Diagnostics for /admin/model-info (never loads torch)."""
    meta = read_meta()
    if meta is None:
        return {"trained": False, "model_dir": str(model_dir())}
    return {
        "trained": True,
        "loaded": "model" in _STATE,
        "base_model": meta.get("base_model"),
        "temperature": meta.get("temperature"),
        "cv_metrics": meta.get("cv_metrics"),
        "regression_accuracy": meta.get("regression_accuracy"),
        "trained_at": meta.get("trained_at"),
    }


def _load() -> Dict[str, Any]:
    if "model" in _STATE:
        return _STATE
    with _LOCK:
        if "model" in _STATE:
            return _STATE
        meta = read_meta()
        if meta is None:
            raise TransformerUnavailable(
                f"No trained DistilBERT model in {model_dir()}. Run train_distilbert.py."
            )
        try:
            import torch
            from transformers import AutoModelForSequenceClassification, AutoTokenizer
        except ImportError as exc:
            raise TransformerUnavailable(
                "torch/transformers are not installed (pip install -r requirements-ml.txt)."
            ) from exc

        tokenizer = AutoTokenizer.from_pretrained(model_dir())
        model = AutoModelForSequenceClassification.from_pretrained(model_dir())
        model.eval()
        _STATE.update(
            torch=torch,
            tokenizer=tokenizer,
            model=model,
            classes=meta["classes"],
            temperature=float(meta.get("temperature") or 1.0),
        )
        logger.info("Loaded DistilBERT model from %s", model_dir())
    return _STATE


def predict_proba(text: str, classes: Optional[List[str]] = None) -> Dict[str, float]:
    """Calibrated class probabilities ``{category_id: p}`` for one description.

    ``classes`` (the categories the rest of the app knows) is used to align the
    output; categories the transformer was not trained on get probability 0.
    """
    state = _load()
    torch = state["torch"]
    enc = state["tokenizer"](
        text, truncation=True, max_length=MAX_LENGTH, return_tensors="pt"
    )
    with torch.no_grad():
        logits = state["model"](**enc).logits[0]
    # Temperature scaling (fitted on out-of-fold predictions) makes the
    # softmax output usable as a confidence score.
    probs = torch.softmax(logits / state["temperature"], dim=-1).tolist()
    by_class = dict(zip(state["classes"], probs))
    if classes is None:
        return by_class
    return {cid: float(by_class.get(cid, 0.0)) for cid in classes}
