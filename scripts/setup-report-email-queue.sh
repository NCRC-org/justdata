#!/bin/bash
# One-time setup for DataExplorer's "Email me when it's ready" (apps/dataexplorer/report_email.py).
# Creates the Cloud Tasks queue and lets the testing site add tasks to it. Safe to run again.
# The testing service only: staging and production do not have the mail settings.
set -euo pipefail

PROJECT="justdata-ncrc"
REGION="us-east1"
SERVICE="justdata-testing"
QUEUE="report-follow-up"      # REPORT_TASK_QUEUE in .github/workflows/deploy-cloudrun.yml

gcloud services enable cloudtasks.googleapis.com --project "$PROJECT"

if gcloud tasks queues describe "$QUEUE" --location "$REGION" --project "$PROJECT" >/dev/null 2>&1; then
  ACTION=update
else
  ACTION=create
fi
# A task is called again every 2 to 5 minutes until its report is done, for at most 3 hours.
gcloud tasks queues "$ACTION" "$QUEUE" --location "$REGION" --project "$PROJECT" \
  --max-attempts=100 --max-retry-duration=10800s --min-backoff=120s --max-backoff=300s --max-doublings=1 \
  --max-concurrent-dispatches=5

RUNTIME_SA=$(gcloud run services describe "$SERVICE" --region "$REGION" --project "$PROJECT" \
  --format 'value(spec.template.spec.serviceAccountName)')
[ -n "$RUNTIME_SA" ] || { echo "Could not read the service account of $SERVICE"; exit 1; }
gcloud tasks queues add-iam-policy-binding "$QUEUE" --location "$REGION" --project "$PROJECT" \
  --member "serviceAccount:$RUNTIME_SA" --role roles/cloudtasks.enqueuer

echo "Queue $QUEUE is ready; $RUNTIME_SA can add tasks to it."
