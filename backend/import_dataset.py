"""Import the synthetic seed dataset (``../dataset/*.json``) into MongoDB.

Works against any MongoDB the backend is configured for (local or Atlas):
it reads ``MONGODB_URI`` / ``DATABASE_NAME`` from ``backend/.env``.

The import is idempotent: every record is upserted on its natural key, so
re-running it never creates duplicates and never touches other collections.
Re-running does reset the seed lawyers' slots to the file's state.

Slot dates in the seed files are fixed; by default they are shifted forward so
the earliest slot is tomorrow (otherwise nothing is bookable once they pass).

Usage (from ``backend``, virtualenv active):

    python import_dataset.py            # upsert all five files
    python import_dataset.py --dry-run  # show what would be imported
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from pymongo import MongoClient, UpdateOne

from app.config import settings

DATASET_DIR = Path(__file__).resolve().parent.parent / "dataset"

# file -> (collection the app reads, natural key fields used for upserts)
IMPORTS = [
    ("legal_categories.json", "legal_categories_temp", ["category_id"]),
    ("lawyers.json", "lawyer_temp", ["lawyer_id"]),
    ("case_training_data.json", "case_training_data_temp", ["category_id", "text"]),
    ("cases.json", "case_temp", ["case_id"]),
    ("appointments.json", "appointment_temp", ["appointment_id"]),
]


def _redact(uri: str) -> str:
    """Hide the password in a connection string before printing it."""
    if "@" not in uri or "://" not in uri:
        return uri
    scheme, rest = uri.split("://", 1)
    creds, host = rest.split("@", 1)
    user = creds.split(":", 1)[0]
    return f"{scheme}://{user}:****@{host}"


def _shift_dates(datasets: dict) -> int:
    """Move all slot/appointment dates forward so the earliest is tomorrow.

    The seed file has fixed dates; once they pass, the app (correctly) hides
    past slots and nothing can be booked. Spacing between dates is preserved.
    Returns the number of days shifted (0 if already in the future).
    """
    dates = [s["date"] for l in datasets["lawyers.json"] for s in l.get("available_slots", [])]
    dates += [a["date"] for a in datasets["appointments.json"] if a.get("date")]
    if not dates:
        return 0
    earliest = dt.date.fromisoformat(min(dates))
    tomorrow = dt.date.today() + dt.timedelta(days=1)
    delta = (tomorrow - earliest).days
    if delta <= 0:
        return 0

    def shift(d: str) -> str:
        return (dt.date.fromisoformat(d) + dt.timedelta(days=delta)).isoformat()

    for lawyer in datasets["lawyers.json"]:
        for slot in lawyer.get("available_slots", []):
            slot["date"] = shift(slot["date"])
    for appt in datasets["appointments.json"]:
        if appt.get("date"):
            appt["date"] = shift(appt["date"])
    return delta


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="only report counts")
    parser.add_argument(
        "--keep-dates", action="store_true",
        help="import slot dates exactly as in the files (may be in the past)",
    )
    args = parser.parse_args()

    datasets = {
        filename: json.loads((DATASET_DIR / filename).read_text(encoding="utf-8"))
        for filename, _, _ in IMPORTS
    }
    if not args.keep_dates:
        days = _shift_dates(datasets)
        if days:
            print(f"Shifted slot/appointment dates forward by {days} days (use --keep-dates to skip).")

    print(f"Target: {_redact(settings.MONGODB_URI)}  database={settings.DATABASE_NAME}")
    client = MongoClient(settings.MONGODB_URI, serverSelectionTimeoutMS=10000)
    try:
        client.admin.command("ping")
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: cannot reach MongoDB: {exc}")
        return 1
    db = client[settings.DATABASE_NAME]

    for filename, collection, keys in IMPORTS:
        records = datasets[filename]
        if args.dry_run:
            print(f"  {filename:28s} -> {collection:26s} {len(records)} records (dry run)")
            continue
        ops = [
            UpdateOne({k: r[k] for k in keys}, {"$set": r}, upsert=True)
            for r in records
        ]
        result = db[collection].bulk_write(ops, ordered=False)
        total = db[collection].count_documents({})
        print(
            f"  {filename:28s} -> {collection:26s} "
            f"inserted={result.upserted_count} updated={result.modified_count} total={total}"
        )

    client.close()
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
