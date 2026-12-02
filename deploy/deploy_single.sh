#!/usr/bin/env bash
# Deploy everything as ONE Cloud Run service (agents talk A2A over localhost,
# MCP over HTTP on :9101-9104). Handy for a quick standalone demo.   bash deploy/deploy_single.sh
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT="${PROJECT:-qi-ai-sbx}"
REGION="${REGION:-us-central1}"
SERVICE="${SERVICE:-adk-sop}"
IMAGE="${REGION}-docker.pkg.dev/${PROJECT}/qi-ai-cloudrun/adk-sop:latest"
SA="${SA:-sop-forecast-run@${PROJECT}.iam.gserviceaccount.com}"

gcloud config set project "$PROJECT" >/dev/null
gcloud builds submit --config deploy/cloudbuild.yaml --substitutions "_IMAGE=${IMAGE}" \
  --project "$PROJECT" --region "$REGION" --default-buckets-behavior=regional-user-owned-bucket .
gcloud run deploy "$SERVICE" --image "$IMAGE" --region "$REGION" --service-account "$SA" \
  --no-invoker-iam-check --memory 2Gi --cpu 2 --timeout 300 \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=${PROJECT},GOOGLE_CLOUD_LOCATION=${REGION},GEMINI_PROJECT=${PROJECT},GEMINI_LOCATION=${REGION},RUN_STORE=/tmp/sop_runs" --quiet
gcloud run services describe "$SERVICE" --region "$REGION" --format='value(status.url)'
