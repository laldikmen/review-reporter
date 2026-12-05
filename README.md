# Review Reporter

[![CI](https://github.com/laldikmen/review-reporter/actions/workflows/ci.yml/badge.svg)](https://github.com/laldikmen/review-reporter/actions/workflows/ci.yml)

> Turns App Store and Google Play reviews into a **cited, verified weekly product report** in
> Slack. Every finding quotes real reviews, and code checks each quote and number before it
> is posted.

![A weekly report posted to Slack by the Cloud Run job: headline, a release alert for Duolingo iOS 7.150.0 crashes, five findings with quotes and review IDs, a verification line, and a link to the full report](docs/slack.png)

<sub>A real report from the deployed job (2026-12-05). The release alert is a statistical test on SQL counts; all five findings passed the quote, review-ID and number checks.</sub>

**Demo (84 s):** asking Claude Desktop about the reviews through the [MCP server](#ask-claude-about-the-reviews-mcp).
It finds the Duolingo iOS 7.150.0 crash with the release alert and quoted reviews, then compares
ratings across apps and stores.

[![Demo video: Claude Desktop answers "what broke in Duolingo's newest iOS version?" from the review database, with numbers, the release alert and quoted reviews](docs/demo.jpg)](docs/demo.mp4)

<sub>Click the image to play the video (`docs/demo.mp4`).</sub>

**Why:** product teams get hundreds of reviews per release and rarely read them. This agent reads
them, sorts them into a configurable set of categories, compares releases, and posts a short report
every Monday. LLMs are good at reading reviews and bad at being trusted, so the design treats every
model output as a claim to check: labels are validated, quotes must appear word for word in the
cited review, and numbers come from SQL.

It runs on Google Cloud as a weekly Cloud Run job and currently tracks Clash Royale, Revolut and
Duolingo (3,772 reviews). Apps are configured in YAML; the pipeline is app-agnostic.

## Results

All numbers below are measured, not estimated.

**Classification vs my 150 hand-labeled gold reviews**, with the current prompt (v2):

| | Claude Haiku 5.5 | Claude Sonnet 5.5 | Gemini (`gemini-4-hydrogen`, free tier) |
|---|---|---|---|
| Category accuracy | **90.7%** | 88.0% | 88.0% |
| Category macro-F1 | **0.77** | 0.73 | 0.68 |
| Severity accuracy | 94.7% | 94.7% | 92.0% |
| Evidence quotes found verbatim | 98.0% | 98.7% | 100% |
| Cost per 1,000 reviews | $0.10 | $1.07 | $0 (about 20 requests a day) |

**Prompt v1 → v2** (same model, same 150 reviews, 95% intervals from a paired bootstrap):

| Haiku | v1 | v2 | Change | 95% interval |
|---|---|---|---|---|
| Category accuracy | 86.7% | 90.7% | **+4.0 pts** | +1.3 to +7.3 |
| Category macro-F1 | 0.72 | 0.77 | +0.05 | +0.00 to +0.12 |

v2 fixed 6 reviews v1 got wrong and broke none. The accuracy interval excludes zero, so the
gain is unlikely to be noise. v2 only rewrote category definitions (see Evaluation).

**Which model to run** (all v2, same 150 reviews):

![Cost vs quality: Haiku 90.7% at $0.10 per 1,000 reviews, Sonnet 88.0% at $1.07, Gemini 88.0% on the free tier](docs/cost_quality.svg)

- **Sonnet costs about 11× as much and is not more accurate.** Against Haiku it is −2.7 pts
  (interval −6.0 to +1.3): it fixed 2 of Haiku's mistakes and made 6 new ones.
- **Gemini ties on accuracy but is weaker on rare categories.** Haiku's accuracy lead (+2.7 pts,
  interval −0.7 to +6.7) could be noise, but its macro-F1 lead (+0.09, interval +0.01 to +0.18)
  holds. Gemini's free tier also allows only about 20 requests a day.

So Haiku classifies in production, and Sonnet writes only the one weekly summary. The chart is
generated from the database by [`scripts/cost_quality_chart.py`](scripts/cost_quality_chart.py)
(accuracy with 95% Wilson intervals; cost is each model's measured gold-set run).

**Cost and speed:**

| | |
|---|---|
| Classification (Haiku, batches of 20) | **$0.10 per 1,000 reviews** ($0.38 for all 3,772) |
| Weekly summary (Sonnet 5.5, one call) | $0.045 per report |
| Real cloud run: fetch + classify 102 new reviews + report + Slack | **$0.049, 49 s** |
| GCP (Cloud Run, Scheduler, Secret Manager, Storage, Artifact Registry) | a few cents a month at this volume |

A cheap model does the high-volume work and a stronger model writes the one summary per week.
Every call is logged with tokens, cost and latency (`review-reporter costs`).

### Release alerts

Every report checks whether any problem category rose in an app's newest version compared
with the previous one: a one-sided Fisher exact test per category, Holm-corrected across all
comparisons, and an alert only if the adjusted p < 0.05, the share rose 3+ points, and at least
5 reviews are affected. Alerts come from SQL counts and this test, not from the model, so they
appear even if the summary fails.

On the current data, 31 comparisons produced one alert:

> duolingo (apple) bug_crash: 13% of 7.150.0 reviews (40 of 300) vs 4% of 7.149.2 (12 of 300),
> +9 pts (p < 0.001)

That's the same launch crash the summary model described from the review text, confirmed
independently by the numbers. Clash Royale's iOS update, by contrast, raised `praise` from 20%
to 36% and triggered nothing.

### What the checks caught

These are real cases from building and running it:

- **37 invented evidence quotes** out of 3,772 labels (1.0%): the quote isn't in the review it
  was attached to (the two I traced weren't anywhere in the dataset). These labels are stored with
  `quote_verified = false`, and the evaluation reports the rate.
- **A fabricated citation:** the summary model cited `play:8b2f7c6c-placeholder`, a review ID
  that doesn't exist. The claim was dropped before reaching Slack.
- **Recomputed numbers:** the model wrote "bug_crash share rose from 3.6% to 6.8%" while the
  table showed 4% and 7%. The claim was dropped, and the fix was to give the model the table's
  own rounded numbers, so it has nothing to recompute.
- **Stale data looking like good news:** with 8-day-old data the first report said "No notable
  issues this week". It now says no reviews arrived, so a broken fetch can't pass for a quiet week.

Across the 4 reports with a summary so far, 22 claims were kept and 2 dropped.

## How it works

```mermaid
flowchart LR
    A[App Store RSS] --> F[fetch]
    P[Google Play] --> F
    F --> DB[(DuckDB)]
    DB --> C["classify<br/>Haiku, Pydantic-validated,<br/>quote checked"]
    C --> DB
    DB --> T["SQL trends<br/>week vs week,<br/>version vs version"]
    T --> AL["release alerts<br/>Fisher exact + Holm"]
    AL --> SL
    T --> S["summary<br/>Sonnet, cites review IDs"]
    S --> V{"verifier<br/>quotes, IDs, numbers"}
    V -->|kept claims| SL[Slack]
    V --> MD[Markdown report]
```

1. **Fetch** recent reviews for every app and store in `config/apps.yaml` (reviewer names are not
   stored). Re-fetching is idempotent.
2. **Classify** reviews in parallel batches into the categories in `config/taxonomy.yaml`, with
   severity, sentiment, feature and an evidence quote. Output is validated with Pydantic; unknown
   categories, unknown or duplicate review IDs are rejected, and each quote is checked against its
   review. Labels are keyed by model and `prompt_version`, so models and prompts can be compared
   on the same data.
3. **Trends** in SQL: each category's share of an app's reviews this week vs last week, and newest
   app version vs the previous one, per store (Play and iOS number versions differently).
   **Release alerts** (`alerts.py`) test each problem category's rise between those two
   versions and go at the top of the Slack message.
4. **Summary:** the strong model gets the SQL tables and up to 12 example reviews per app
   (excluding `praise` and `other`, most severe first), and writes at most 6 findings. Each must cite review IDs and quote them word for word.
5. **Verify** (`grounding.py`): a claim is dropped if a cited review doesn't exist, a quote isn't
   in the cited reviews, or a number isn't in the SQL tables or the cited reviews.
6. **Deliver:** the findings go to Slack; the full report with tables is saved as Markdown (to
   Cloud Storage in the cloud) and linked from the Slack message.

## Evaluation

- **Gold set:** 150 reviews (50 per app) that I labeled by hand with `review-reporter label`,
  without seeing model output. Stored in `data/gold/gold_labels.csv`. No AI tool was allowed to
  create or edit it; a model grading itself against labels it wrote would measure nothing.
- **Metrics** (`review-reporter evaluate`): accuracy, per-category precision, recall and F1,
  severity accuracy, quote verification rate, and the most common confusions.
- **Comparisons** (`review-reporter compare MODEL@v1 MODEL@v2`): two runs on the same gold
  reviews, with the change in accuracy and macro-F1, a 95% paired-bootstrap interval, and how
  many reviews were fixed or broken.
- **From errors to prompt v2:** v1's disagreements were mostly about category boundaries, not
  model mistakes:
  - Positive comments about the content (lessons, gameplay) got `core_experience` instead of
    `praise`, because its definition said "core features working well or badly".
  - Network errors fell between `performance` and `bug_crash`.
  - "Lost progress" was listed under `account_access`, but is often a bug.
  - Requests for more content were split between `feature_request` and `core_experience`.

  I decided each boundary (positive content → `praise`; progress lost to a bug → `bug_crash`,
  to a ban or logout → `account_access`; network errors → `bug_crash`; asking wins →
  `feature_request`; short positive reviews → `praise`). v2 wrote those into the category
  definitions in `config/taxonomy.yaml`, and the gold labels were not changed to match.
- **Still open:** requests for content are still sometimes labeled `core_experience` (3 of
  Haiku's 14 errors), and 2 gold labels I made before v2 call network errors `performance`.
- **Caveat:** 90 of the 150 gold labels are `praise`, and `ads` and `support` don't appear at
  all, so F1 for rare categories rests on 2–7 examples and is noisy. Macro-F1 averages only
  categories present in the gold set.

## How I built it with AI

I built this with Claude Code as a pair programmer. I set the scope, chose the apps and
categories, labeled the gold set, and reviewed every change; each behavior change came with a
test. Rules in [`CLAUDE.md`](CLAUDE.md) kept the AI away from the gold labels and secrets, and
required that report numbers come from SQL.

Mistakes the AI made, and how they were caught:

- **Undercounted cost.** The first Gemini client ignored thinking tokens, which are billed as
  output but reported separately. Fixed and covered by a test.
- **Retried what can't succeed.** Retry logic treated Gemini's daily quota like the per-minute
  one and waited about 10 minutes before failing. It now fails fast on daily limits.
- **Sent a parameter the API rejects.** `temperature` returns a 400 on current Claude models.
- **Trusted a library's argument.** Google Play fetches returned 400 reviews with a cap of 300;
  the library ignores `count` when paginating. Caught by inspecting the first real fetch.
- **A link to a file that no longer exists.** The Slack message pointed to a Markdown report
  saved on Cloud Run's disk, which is wiped after each run. Caught in the first cloud run; reports
  now go to Cloud Storage.
- **Assumed one version format per store.** Version ranking sorted version numbers as numbers,
  so Clash Royale's old Play build code `160635013` ranked above the new `17.456.261206` and the
  release comparison ran backwards. Found when the first release alerts ran on real data.
- **A check that was too strict for its input.** The number check dropped a valid finding
  because the model was given raw fractions and rounded them its own way. The fix changed the
  input, not the check.

## Run it

```bash
pip install -e ".[dev]"
cp .env.example .env                  # add ANTHROPIC_API_KEY (and/or Gemini settings)
review-reporter fetch
review-reporter classify --limit 40   # try a small batch first
review-reporter label -n 150          # hand-label the gold set
review-reporter classify --gold       # label only gold reviews (cheap evaluation)
review-reporter evaluate
review-reporter report --slack
review-reporter costs                 # tokens, $ and run time per run
```

`LLM_PROVIDER` picks the classifier (`anthropic`, `gemini` or `fake`); `SUMMARY_MODEL` can be a
different, stronger model from either provider. Prices are per model in `config/pricing.yaml`.

Tests run offline with a fake model and never call a real API: `pytest -q` (34 tests). CI runs
lint and tests on every push.

## Ask Claude about the reviews (MCP)

`review-reporter mcp` serves the review database to Claude Desktop, Claude Code or any MCP client,
so you can ask follow-up questions the weekly report doesn't answer ([demo video](docs/demo.mp4)):

- "What changed for Duolingo in the newest iOS version? Show me the worst reviews."
- "Which Revolut complaints mention fees, and how many are high severity?"
- "Compare average ratings across apps and stores."

| Tool | What it returns |
|---|---|
| `overview` | Apps, stores, review counts and dates, the label set in use, category definitions |
| `category_trends` | Category shares, last N days vs the N before (same SQL as the report) |
| `release_comparison` | Newest vs previous version per store, plus the statistical release alerts |
| `search_reviews` | Reviews by text, app, category, severity, version or recency |
| `get_review` | One review with every label any model or prompt version gave it |
| `query_sql` | Any read-only DuckDB query, up to 200 rows |

**Read-only by construction**, not by asking the model nicely: every call opens the DuckDB file
read-only with external access disabled and the configuration locked. Tests check that even
`query_sql` can't delete or drop data, read other files (`read_csv('/etc/passwd')`), export,
attach another database, install extensions, or turn the lock off. All tools are marked
read-only in their MCP annotations.

Add it to Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "review-reporter": {
      "command": "/path/to/review-reporter/.venv/bin/review-reporter",
      "args": ["mcp"]
    }
  }
}
```

or to Claude Code: `claude mcp add review-reporter -- /path/to/review-reporter/.venv/bin/review-reporter mcp`.

It reads `data/reviews.duckdb` by default. To query what the cloud job has collected, copy the
database from the bucket and point `REVIEWS_DB` at it (add `"env": {"REVIEWS_DB": "..."}` to the
config above):

```bash
gcloud storage cp gs://<your-bucket>/reviews.duckdb data/cloud.duckdb
```

## Deploy (Cloud Run job + Cloud Scheduler)

```
Cloud Scheduler (Mon 08:00 UTC) ──> Cloud Run job: review-reporter run-weekly ──> Slack
                                       │  API keys + webhook from Secret Manager
                                       └─ DuckDB file and reports in a Cloud Storage bucket
```

```bash
gcloud auth login
PROJECT_ID=<your-project> ./deploy/deploy.sh
gcloud run jobs execute review-reporter --region europe-west1 --wait   # first run by hand
```

[`deploy/deploy.sh`](deploy/deploy.sh) enables the APIs, creates a service account with only the
roles it needs (read its secrets, write its bucket, run its job), asks for secret values with
hidden input (it never reads `.env`), seeds the bucket with the local database, builds the image
with Cloud Build and creates the weekly trigger. It is safe to re-run. Defaults: Haiku classifies,
Sonnet summarizes; Gemini's free tier (about 20 requests a day) is too small for a weekly run.

Cloud Run's disk is wiped after each run, so the DuckDB file is downloaded from the bucket at the
start and uploaded at the end. That's fine for one weekly writer; concurrent runs would need
Postgres.

## Limitations

- App Store RSS returns only the most recent reviews, and Google Play scraping is unofficial and
  may break. For a busy app the newest 300 reviews can all be from one or two days, so the weekly
  table compares category *shares*, not raw counts.
- Reviews are fetched with `country=us`, `lang=en`, but some are in other languages (e.g.
  Spanish). The model labels them, but the gold set is mostly English.
- The number check allows any number that appears in the cited reviews or the tables, including
  version prefixes. It stops invented statistics, not every possible misuse of a real number.
- The gold set is small and skewed toward `praise` (see Evaluation).
- Some apps report both dotted versions and bare build numbers in one store (Clash Royale on
  Play: `17.456.261206` and `160635013`). They can't be ordered against each other, so build
  numbers are skipped, and that store gets no release comparison until two dotted versions
  have enough reviews. This is why Clash Royale's post-update login problems on Play show up
  in the summary but not as an alert.
- Release alerts compare the reviews the stores return, which are the newest ones, so the
  previous version is represented by its last days, not its whole life.

## Stack

Python · Pydantic · DuckDB (SQL) · Claude API (Haiku, Sonnet) · Gemini API · MCP · Google Cloud Run,
Scheduler, Secret Manager, Cloud Storage, Cloud Build · Slack webhooks · GitHub Actions
