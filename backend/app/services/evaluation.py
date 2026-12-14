"""Shared, leakage-aware evaluation helpers.

The synthetic training data is templated: every category has a few "core"
sentences, each repeated behind boilerplate lead-ins ("Please help me with
this legal issue: ..."). A random split would put the same core sentence in
both train and test and inflate accuracy, so every evaluation here groups
examples by their core sentence (``core_group``) and uses
``StratifiedGroupKFold``. Both the TF-IDF model and DistilBERT are scored with
the same folds, so their numbers are directly comparable.
"""
from __future__ import annotations

from typing import Dict, Iterator, List, Sequence, Tuple

from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score
from sklearn.model_selection import StratifiedGroupKFold

# Boilerplate lead-ins used by the synthetic dataset (already cleaned:
# lowercase, no punctuation).
TEMPLATE_PREFIXES = [
    "please help me with this legal issue",
    "i am looking for a lawyer because",
    "my situation is that",
    "i need legal assistance regarding this matter",
    "can you classify this case",
    "the problem i want advice on is",
    "i would like to know my legal rights because",
    "i need to discuss the following issue with a lawyer",
    "this matter concerns the following",
    "i want to take legal action or understand my options because",
]

CV_FOLDS = 5
CV_SEED = 42


def core_group(cleaned_text: str) -> str:
    """Strip a known template lead-in so near-duplicates share one group."""
    t = cleaned_text.strip()
    for p in TEMPLATE_PREFIXES:
        if t.startswith(p):
            return t[len(p):].strip()
    return t


def group_kfold(
    labels: Sequence[str], groups: Sequence[str], n_splits: int = CV_FOLDS
) -> Iterator[Tuple[List[int], List[int]]]:
    """Yield (train_idx, test_idx) with no core sentence on both sides."""
    skf = StratifiedGroupKFold(n_splits=n_splits, shuffle=True, random_state=CV_SEED)
    dummy = list(range(len(labels)))
    for tr, te in skf.split(dummy, labels, groups):
        yield list(tr), list(te)


def metrics(y_true: Sequence[str], y_pred: Sequence[str]) -> Dict[str, float]:
    return {
        "accuracy": round(accuracy_score(y_true, y_pred), 4),
        "macro_precision": round(precision_score(y_true, y_pred, average="macro", zero_division=0), 4),
        "macro_recall": round(recall_score(y_true, y_pred, average="macro", zero_division=0), 4),
        "macro_f1": round(f1_score(y_true, y_pred, average="macro", zero_division=0), 4),
    }


# Hand-written, natural-language examples that are NOT in the training data.
# This is the closest thing to "real user input" the project has, so it is the
# most honest signal of how a model generalises beyond the templates.
REGRESSION_SUITE: List[Tuple[str, str]] = [
    # --- property-related ---
    ("My neighbour is claiming ownership of a portion of my land.", "PRO01"),
    ("My landlord refuses to return my rental security deposit.", "PRO02"),
    ("There is a dispute over the legal ownership of inherited property.", "PRO03"),
    ("A contractor failed to complete the agreed renovation work.", "CON01"),
    ("Someone forged property documents to claim ownership of my house.", "FRA01"),
    ("A person threatened to assault me during a property boundary dispute.", "CRI01"),
    ("My apartment purchase agreement was breached by the seller.", "CON01"),
    ("I paid for a property, but the seller refuses to transfer ownership.", "PRO01"),
    # --- every other category ---
    ("My bank has charged me unfair fees and interest on my loan.", "BANK01"),
    ("Someone owes me money and is refusing to repay the debt.", "CIV01"),
    ("The directors of my company are fighting over control of the business.", "COM01"),
    ("I want to register a new private limited company and need help with the paperwork.", "COM02"),
    ("The vendor breached our signed agreement and refuses to deliver.", "CON01"),
    ("I bought a defective product and the seller will not give a refund.", "CON02"),
    ("I have been accused of a criminal offence and need defence advice.", "CRI01"),
    ("I was tricked into sending money to an online scammer.", "CYB01"),
    ("My university rejected my exam grievance without explanation.", "EDU01"),
    ("I was fired from my job without notice and want to challenge it.", "EMP01"),
    ("My employer has not paid my salary for three months.", "EMP02"),
    ("A factory near my home is dumping waste and causing pollution.", "ENV01"),
    ("My spouse and I have a serious disagreement about our marriage.", "FAM01"),
    ("I want to file for divorce and need to understand the process.", "FAM02"),
    ("My ex-partner and I disagree about child custody.", "FAM03"),
    ("My spouse stopped paying maintenance and I need financial support.", "FAM04"),
    ("I was deceived into paying for a service with false information.", "FRA01"),
    ("My visa application was refused and I want to appeal.", "IMM01"),
    ("My insurance company rejected my claim without a valid reason.", "INS01"),
    ("Another company is using my trademark without permission.", "IPR01"),
    ("A hospital made a mistake during my surgery and I want to sue.", "MED01"),
    ("My landlord is trying to evict me without notice.", "PRO02"),
    ("My siblings are fighting over our father's will and estate.", "PRO03"),
    ("I received an income tax notice and need help responding.", "TAX01"),
    # --- overlapping / ambiguous ---
    ("My employer is harassing me at work and I fear for my safety.", "EMP01"),
    ("Someone is threatening me and demanding money.", "CRI01"),
    ("I lost my job and my employer will not pay my final settlement.", "EMP02"),
]
