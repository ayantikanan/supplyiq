#!/usr/bin/env bash
# Deploy SupplyIQ as Cloud Run services from one image:
#   4 independent remote A2A agents · adk-orchestrator (UI) · adk-mcp-tools (optional)
# Each agent runs its own MCP tool server inside its own container, so no agent
# depends on another service. The orchestrator runs them by dependency
# (Data Steward -> Forecaster -> [Stock Planner || Cost]). They share a GCS
# run-store. Run from anywhere:   bash deploy/deploy_multi.sh
set -uo pipefail
cd "$(dirname "$0")/.."                       # repo root (build context)

PROJECT="${PROJECT:-qi-ai-sbx}"
REGION="${REGION:-us-central1}"
REPO="${REGION}-docker.pkg.dev/${PROJECT}/qi-ai-cloudrun"
IMAGE="${REPO}/adk-sop:latest"
SA="${SA:-sop-forecast-run@${PROJECT}.iam.gserviceaccount.com}"
BUCKET="${BUCKET:-${PROJECT}-adk-sop-runs}"
MODEL="${MODEL:-gemini-2.5-flash}"
COMMON_ENV="GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=${PROJECT},GOOGLE_CLOUD_LOCATION=${REGION},GEMINI_PROJECT=${PROJECT},GEMINI_LOCATION=${REGION},ADK_MODEL=${MODEL},RUN_STORE=gs://${BUCKET}"

retry(){ local n=$1 d=$2; shift 2; local i=1; while true; do "$@" && { echo "   [ok] $d"; return 0; }; [ $i -ge $n ] && { echo "   [FAIL] $d"; return 1; }; echo "   [retry $i/$n] $d"; sleep 6; i=$((i+1)); done; }
url(){ gcloud run services describe "$1" --region "$REGION" --project "$PROJECT" --format='value(status.url)' 2>/dev/null; }

echo ">> [0/6] project, APIs, Artifact Registry repo, GCS bucket"
gcloud config set project "$PROJECT" >/dev/null
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com aiplatform.googleapis.com storage.googleapis.com >/dev/null
gcloud artifacts repositories describe qi-ai-cloudrun --location "$REGION" >/dev/null 2>&1 || \
  gcloud artifacts repositories create qi-ai-cloudrun --repository-format=docker --location "$REGION" --quiet >/dev/null 2>&1 || true
gcloud storage buckets describe "gs://${BUCKET}" >/dev/null 2>&1 || \
  gcloud storage buckets create "gs://${BUCKET}" --location "$REGION" --uniform-bucket-level-access >/dev/null
retry 3 "bucket IAM -> SA" gcloud storage buckets add-iam-policy-binding "gs://${BUCKET}" \
  --member "serviceAccount:${SA}" --role roles/storage.objectAdmin >/dev/null

echo ">> [1/6] build the image once (deploy/Dockerfile)"
retry 3 "cloud build" gcloud builds submit --config deploy/cloudbuild.yaml --substitutions "_IMAGE=${IMAGE}" \
  --project "$PROJECT" --region "$REGION" --default-buckets-behavior=regional-user-owned-bucket . || exit 1

COMMON=(--region "$REGION" --project "$PROJECT" --image "$IMAGE" --service-account "$SA"
        --no-invoker-iam-check --port 8080 --memory 2Gi --cpu 2 --timeout 300 --max-instances 3 --cpu-boost)
deploy(){ local svc=$1 env=$2; retry 5 "deploy $svc" gcloud run deploy "$svc" "${COMMON[@]}" --set-env-vars "$env" --quiet >/dev/null; }

echo ">> [2/6] MCP tools server (optional: all four tools at /mcp for other MCP clients;"
echo "         the agents do not use it, each runs its own tool server)"
deploy adk-mcp-tools "${COMMON_ENV},SERVICE_ROLE=mcp"
MCP=$(url adk-mcp-tools)

echo ">> [3/6] the 4 remote A2A agents (each with its own MCP tool server inside)"
deploy adk-data-steward  "${COMMON_ENV},SERVICE_ROLE=data-steward"
deploy adk-forecaster    "${COMMON_ENV},SERVICE_ROLE=forecaster"
deploy adk-stock-planner "${COMMON_ENV},SERVICE_ROLE=stock-planner"
deploy adk-cost          "${COMMON_ENV},SERVICE_ROLE=cost"
DS=$(url adk-data-steward); FC=$(url adk-forecaster); SP=$(url adk-stock-planner); CO=$(url adk-cost)

echo ">> [4/6] re-deploy each agent with its PUBLIC_URL (correct A2A agent card)"
deploy adk-data-steward  "${COMMON_ENV},SERVICE_ROLE=data-steward,PUBLIC_URL=${DS}"
deploy adk-forecaster    "${COMMON_ENV},SERVICE_ROLE=forecaster,PUBLIC_URL=${FC}"
deploy adk-stock-planner "${COMMON_ENV},SERVICE_ROLE=stock-planner,PUBLIC_URL=${SP}"
deploy adk-cost          "${COMMON_ENV},SERVICE_ROLE=cost,PUBLIC_URL=${CO}"

echo ">> [5/6] orchestrator + UI, wired to the agents"
deploy adk-orchestrator "${COMMON_ENV},SERVICE_ROLE=orchestrator,DATA_STEWARD_URL=${DS},FORECASTER_URL=${FC},STOCK_PLANNER_URL=${SP},COST_URL=${CO}"
ORCH=$(url adk-orchestrator)

echo ">> [6/6] done"
echo "   mcp tools    : $MCP/mcp   (optional, for other MCP clients)"
echo "   data-steward : $DS"
echo "   forecaster   : $FC"
echo "   stock-planner: $SP"
echo "   cost         : $CO"
echo "   UI (open)    : $ORCH"
