#!/usr/bin/env bash
# Deploy review-reporter as a weekly Cloud Run job on Google Cloud.
#
#   Cloud Scheduler (weekly cron) -> Cloud Run job (container: `review-reporter run-weekly`)
#       secrets: Secret Manager   DB file: Cloud Storage bucket (downloaded/uploaded each run)
#
# Usage (from the repo root, after `gcloud auth login`):
#   PROJECT_ID=my-project ./deploy/deploy.sh
#
# Defaults: Claude Haiku classifies (cheap), Claude Sonnet writes the weekly summary
# (one call per week). Gemini's free tier (~20 requests/day) is too small for a weekly
# run; to use Gemini anyway: LLM_PROVIDER=gemini GEMINI_MODEL=<id> SUMMARY_MODEL= ...
#
# Safe to re-run: existing resources are reused, the job is redeployed.
# It asks for secret values interactively (hidden input) and never reads .env.
set -euo pipefail

: "${PROJECT_ID:?set PROJECT_ID}"
REGION="${REGION:-europe-west1}"
JOB="${JOB:-review-reporter}"
BUCKET="${BUCKET:-${PROJECT_ID}-review-reporter}"
SCHEDULE="${SCHEDULE:-0 8 * * 1}"          # Mondays 08:00
TIME_ZONE="${TIME_ZONE:-Etc/UTC}"
LLM_PROVIDER="${LLM_PROVIDER:-anthropic}"
GEMINI_MODEL="${GEMINI_MODEL:-}"
ANTHROPIC_MODEL="${ANTHROPIC_MODEL:-claude-haiku-5-5}"
SUMMARY_MODEL="${SUMMARY_MODEL-claude-sonnet-5-5}"  # set SUMMARY_MODEL= to reuse the classifier
SEED_DB="${SEED_DB:-data/reviews.duckdb}"     # uploaded once if the bucket has no DB yet
GEMINI_RPM="${GEMINI_RPM:-0}"                 # set 5 on the Gemini free tier
SA_NAME="review-reporter"
SA="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud config set project "$PROJECT_ID" >/dev/null

echo "==> Enabling APIs"
gcloud services enable run.googleapis.com cloudscheduler.googleapis.com \
  secretmanager.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  storage.googleapis.com

# Source deploys build with the Compute Engine default service account in new projects;
# it needs the Cloud Run Builder role or the build fails.
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
BUILD_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
if gcloud iam service-accounts describe "$BUILD_SA" >/dev/null 2>&1; then
  gcloud projects add-iam-policy-binding "$PROJECT_ID" --member "serviceAccount:$BUILD_SA" \
    --role roles/run.builder --condition=None >/dev/null
fi

echo "==> Service account"
gcloud iam service-accounts describe "$SA" >/dev/null 2>&1 ||
  gcloud iam service-accounts create "$SA_NAME" --display-name "review-reporter job"

echo "==> Bucket gs://$BUCKET (persists the DuckDB file between runs)"
gcloud storage buckets describe "gs://$BUCKET" >/dev/null 2>&1 ||
  gcloud storage buckets create "gs://$BUCKET" --location "$REGION" --uniform-bucket-level-access
gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member "serviceAccount:$SA" --role roles/storage.objectAdmin >/dev/null
# Seed with the local DB so the first run has history (week-over-week trends) and
# doesn't re-classify reviews that are already labeled. Never overwrites a cloud DB.
DB_OBJECT="gs://$BUCKET/$(basename "$SEED_DB")"
if [[ -f "$SEED_DB" ]] && ! gcloud storage objects describe "$DB_OBJECT" >/dev/null 2>&1; then
  echo "    seeding $DB_OBJECT from $SEED_DB"
  gcloud storage cp "$SEED_DB" "$DB_OBJECT"
fi

# Secrets: created once, values typed in by you (hidden). Re-run with ROTATE=1 to add new versions.
SECRETS=(SLACK_WEBHOOK_URL)
[[ "$LLM_PROVIDER" == "gemini" || "$SUMMARY_MODEL" == gemini* ]] && SECRETS+=(GEMINI_API_KEY)
[[ "$LLM_PROVIDER" == "anthropic" || "$SUMMARY_MODEL" == claude* ]] && SECRETS+=(ANTHROPIC_API_KEY)

SET_SECRETS=""
for name in "${SECRETS[@]}"; do
  if ! gcloud secrets describe "$name" >/dev/null 2>&1; then
    gcloud secrets create "$name" --replication-policy automatic >/dev/null
    NEED_VALUE=1
  else
    NEED_VALUE="${ROTATE:-0}"
  fi
  if [[ "$NEED_VALUE" == "1" ]]; then
    read -r -s -p "Value for $name: " value; echo
    printf '%s' "$value" | gcloud secrets versions add "$name" --data-file=- >/dev/null
    unset value
  fi
  gcloud secrets add-iam-policy-binding "$name" --member "serviceAccount:$SA" \
    --role roles/secretmanager.secretAccessor >/dev/null
  SET_SECRETS+="${name}=${name}:latest,"
done

echo "==> Building and deploying the Cloud Run job (Cloud Build uses the Dockerfile)"
gcloud run jobs deploy "$JOB" \
  --source . \
  --region "$REGION" \
  --service-account "$SA" \
  --tasks 1 --max-retries 1 --task-timeout 90m --memory 1Gi \
  --set-env-vars "LLM_PROVIDER=${LLM_PROVIDER},GEMINI_MODEL=${GEMINI_MODEL},ANTHROPIC_MODEL=${ANTHROPIC_MODEL},SUMMARY_MODEL=${SUMMARY_MODEL},GEMINI_RPM=${GEMINI_RPM},GCS_BUCKET=${BUCKET}" \
  --set-secrets "${SET_SECRETS%,}"

echo "==> Weekly trigger ($SCHEDULE, $TIME_ZONE)"
gcloud run jobs add-iam-policy-binding "$JOB" --region "$REGION" \
  --member "serviceAccount:$SA" --role roles/run.invoker >/dev/null
RUN_URI="https://run.googleapis.com/v2/projects/${PROJECT_ID}/locations/${REGION}/jobs/${JOB}:run"
if gcloud scheduler jobs describe "${JOB}-weekly" --location "$REGION" >/dev/null 2>&1; then
  ACTION=update
else
  ACTION=create
fi
gcloud scheduler jobs "$ACTION" http "${JOB}-weekly" \
  --location "$REGION" --schedule "$SCHEDULE" --time-zone "$TIME_ZONE" \
  --uri "$RUN_URI" --http-method POST \
  --oauth-service-account-email "$SA"

echo
echo "Done. Run it once now:  gcloud run jobs execute $JOB --region $REGION --wait"
echo "Logs:                   gcloud run jobs executions list --job $JOB --region $REGION"
