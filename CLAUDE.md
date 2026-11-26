# CLAUDE.md — context for Claude Code

## What this is
A portfolio project: a scheduled agent that turns App Store + Google Play reviews for any app
into a cited, verified weekly product report posted to Slack. Built to show: LLM automation,
API integration, verification of model output, cost tracking, and a cloud deployment (GCP).

## Commands
- Install: `pip install -e ".[dev]"`
- Tests: `pytest -q` (always run with the fake provider; tests must never call a real API)
- Lint: `ruff check .`
- Pipeline: `review-reporter fetch | classify [--limit N] | label -n 150 | evaluate | report [--slack] | costs | run-weekly`

## Layout
- `config/apps.yaml` — which apps/stores to track. `config/taxonomy.yaml` — categories + prompt_version.
- `src/review_reporter/`: `fetch.py` (stores) → `store.py` (DuckDB) → `classify.py` (LLM labels)
  → `evaluate.py` (vs gold) → `report.py` (SQL trends + verified LLM summary) → `notify.py` (Slack).
- `grounding.py` is the verification core: quotes must appear verbatim in the cited review.
- `llm.py`: one interface over Gemini / Anthropic / Fake, with token+cost logging to `llm_calls`.

## Rules (important)
- NEVER create, edit or "fill in" `data/gold/gold_labels.csv`. Gold labels are hand-made by the
  owner. An LLM writing them would make the evaluation meaningless.
- NEVER read, print or commit `.env` or any key/webhook value.
- Numbers in reports come from SQL only, never from the model.
- Keep model output validated with Pydantic; don't loosen validation to make a test pass.
- Bump `prompt_version` in taxonomy.yaml whenever the classification prompt or categories change.
- Keep tests passing and add a test for each new behaviour. Small, reviewable diffs.

## Plan / status
- [ ] Sat AM: fill `.env`, verify app IDs, `review-reporter fetch`, inspect data in DuckDB
- [ ] Sat PM: `classify --limit 40` and eyeball output; owner hand-labels ~150 reviews (`label`)
- [ ] Sun AM: `classify`, `evaluate`, iterate prompt (bump prompt_version), compare Gemini vs Claude
- [ ] Sun PM: `report --slack`; deploy as Cloud Run job + Cloud Scheduler (weekly), secrets in
      Secret Manager, DB persisted via GCS_BUCKET; README with real numbers + demo video
- Stretch: MCP server exposing "query reviews" to Claude; email delivery; more apps
