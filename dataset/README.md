# JurisLink synthetic MongoDB seed dataset

This dataset is for a local/demo prototype only. All lawyer profiles, contact details, bar-registration identifiers, case records, and appointment records are synthetic placeholders. Do not present them as real legal professionals or real appointments.

## Files and recommended MongoDB collections

- `legal_categories.json` -> `legal_categories` (25 categories)
- `lawyers.json` -> `lawyers` (50 synthetic lawyers; two per category; each has available slots)
- `case_training_data.json` -> `case_training_data` (250 labeled synthetic descriptions; 10 per category)
- `cases.json` -> `cases` (one sample record for dashboard preview; remove it if you want an initially empty case list)
- `appointments.json` -> `appointments` (one sample appointment; remove it if you want an initially empty appointment list)

No login/authentication collection is included. Keep the requested demo credentials hardcoded in the prototype authentication logic: `user / user` and `lawyer / lawyer`.

## Import

Run from a terminal where `mongosh`/`mongoimport` is available. Replace `jurislink` with the name of your existing database if different:

```bash
mongoimport --db jurislink --collection legal_categories --file legal_categories.json --jsonArray
mongoimport --db jurislink --collection lawyers --file lawyers.json --jsonArray
mongoimport --db jurislink --collection case_training_data --file case_training_data.json --jsonArray
mongoimport --db jurislink --collection cases --file cases.json --jsonArray
mongoimport --db jurislink --collection appointments --file appointments.json --jsonArray
```

These commands append records. If you have already imported the dataset and want to re-import it cleanly, first clear only these demo collections or use a fresh local database. Do not drop your existing database or unrelated collections.

## Expected application flow

1. User enters a case title and description.
2. Backend classifies the description against the labeled `case_training_data` and/or category keywords.
3. Backend selects an available lawyer whose `specializations` contains the predicted `category_id`.
4. Backend creates a new case record in `cases` and associates it with the logged-in demo user and selected lawyer.
5. User selects one of that lawyer's `available_slots`; backend atomically marks the slot booked and creates an appointment record in `appointments`.
6. Lawyer dashboard fetches cases and appointments by the logged-in lawyer's ID.

For the demo, the simplest baseline classifier is TF-IDF + Logistic Regression trained from `case_training_data`; alternatively, use a keyword fallback if the ML model cannot be trained. The model should return a category ID that exists in `legal_categories`.

## Important implementation notes

- Keep existing project collections and original datasets untouched.
- Use `category_id` as the stable link between classification and lawyer specializations.
- Do not hardcode a lawyer assignment on the frontend; do it on the backend using MongoDB availability.
- Prevent double-booking by updating a slot only when its status is still `available`.
- The seeded case/appointment are examples only. Filter `demo_only: true` or delete those two seed records if you prefer a clean initial dashboard.
- Synthetic examples are useful for a demo baseline but are not a validated legal classifier. Display the predicted category as a suggestion and let the user correct it.
