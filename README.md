# Review Reporter

> Turns App Store and Google Play reviews for any app into a **cited, verified weekly product
> report** in Slack, and flags issue spikes by app version.

<!-- TODO: add a screenshot of a Slack report + link to a 2-minute demo video -->

**Why:** product teams get hundreds of reviews per release and rarely read them. This agent reads
them, sorts them into a configurable set of categories, and posts a short report every week. Every
claim in the report links back to real reviews, and quotes are checked by code, not by trust.

## Results

<!-- Fill these in with your own measured numbers. Don't estimate. -->

| | Gemini `<model>` | Claude Haiku 5.5 |
|---|---|---|
| Category accuracy (n = `<N>` hand-labeled reviews) | `<x>`% | `<x>`% |
| Category macro-F1 | `<x.xx>` | `<x.xx>` |
| Evidence quotes found verbatim | `<x>`% | `<x>`% |
| Cost per weekly report (`<N>` reviews, 3 apps) | $`<x>` | $`<x>` |
| Report claims dropped by the verifier | `<x>` of `<y>` | `<x>` of `<y>` |

## How it works

```
App Store RSS ─┐                                    ┌─> Slack (weekly)
               ├─> DuckDB ─> LLM classify ─> SQL trends ─> LLM summary ─> verifier ─┤
Google Play ───┘   (dedup)   (Pydantic-       (numbers     (claims cite   (quotes    └─> reports/*.md
                              validated)       from SQL)    review IDs)    must match)
```

1. **Fetch** recent reviews for every app in `config/apps.yaml` (reviewer names are not stored).
2. **Classify** each review with an LLM into the categories in `config/taxonomy.yaml`, with
   severity, sentiment, feature, and an evidence quote. Output is validated with Pydantic; labels
   with unknown categories are rejected, and each evidence quote is checked against the review.
3. **Trends** are computed in SQL: this week vs last week, and newest app version vs the previous one.
4. **Summary:** an LLM writes at most 6 short findings. Each must cite review IDs and quote them
   word for word. `grounding.py` drops any claim whose quote isn't in the cited review.
5. **Deliver** to Slack and save the full report as Markdown.

## Verification and evaluation

- **Gold set:** `<N>` reviews hand-labeled by me (blind to model output) with `review-reporter label`,
  sampled across apps with a fixed seed. Stored in `data/gold/gold_labels.csv`.
- **Metrics:** accuracy, per-category precision/recall/F1, severity accuracy, quote verification rate
  (`review-reporter evaluate`).
- **What I learned from the errors:** <!-- e.g. which categories get confused and what you changed -->

## How I built it with AI

<!-- Required by many AI-engineering roles. Be specific and honest. Examples of what to write:
- Which parts I wrote myself vs. with Claude Code, and how I reviewed the diffs
- 2-3 concrete mistakes the AI made that I caught (and how: a test, reading output, the verifier)
- Why gold labels were done by hand -->

## Run it

```bash
pip install -e ".[dev]"
cp .env.example .env          # add your keys
review-reporter fetch
review-reporter classify --limit 40   # try a small batch first
review-reporter label -n 150          # hand-label the gold set
review-reporter evaluate
review-reporter report --slack
review-reporter costs                 # tokens, $ and run time per run
```

Model prices for cost tracking are in `config/pricing.yaml`, per model, so a cheap classifier
and a stronger `SUMMARY_MODEL` (which may be from another provider) are each costed correctly.

Tests run offline with a fake model: `pytest -q`.

## Deploy (Google Cloud Run job + Cloud Scheduler)

```
Cloud Scheduler (Mon 08:00) ──> Cloud Run job: review-reporter run-weekly ──> Slack
                                   │  secrets from Secret Manager
                                   └─ DuckDB file pulled from / pushed to a GCS bucket
```

```bash
gcloud auth login
PROJECT_ID=<your-project> GEMINI_MODEL=<model-id> ./deploy/deploy.sh
gcloud run jobs execute review-reporter --region europe-west1 --wait   # first run by hand
```

[`deploy/deploy.sh`](deploy/deploy.sh) enables the APIs, creates a service account with only the
roles it needs (read its secrets, write its bucket, run its job), asks for secret values with
hidden input, builds the image with Cloud Build and creates the weekly Scheduler trigger. It is
safe to re-run. `.gcloudignore` keeps `.env` and local data out of the build upload.

Cloud Run's disk is wiped after each run, so the DuckDB file is downloaded from the bucket at
the start of `run-weekly` and uploaded at the end. That is fine for one weekly writer; a job that
ran concurrently would need Postgres instead.

## Limitations

- App Store RSS returns only the most recent reviews (a few hundred); Google Play scraping is
  unofficial and may break. For a busy app the newest 300 reviews can all be from one day, so
  the weekly table compares category *shares*, not raw counts.
- Play and iOS version numbers use different schemes, so version trends are per store.
- English reviews only for now.
- Gold set is small (`<N>`), so per-category numbers for rare categories are noisy.

## Stack

Python · Pydantic · DuckDB (SQL) · Gemini API / Claude API · Google Cloud Run, Scheduler, Secret
Manager, Cloud Storage · Slack webhooks · GitHub Actions
