#!/bin/bash
set -euo pipefail

########################################
# USAGE
########################################

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  cat <<'USAGE'
Usage: create_gcp_service_account.sh [--dry-run] [--mock]

Connects one Google Cloud project to Launchpad. Run it in Cloud Shell (or anywhere `gcloud`
is signed in) as someone who can manage IAM in the project (Owner, or Project IAM Admin +
Service Usage Admin + Service Account Admin).

Safe to run repeatedly. Every run converges the project to the current Launchpad policy:
  - enables the Google APIs Launchpad needs
  - creates two service accounts if missing:
      launchpad-deployer  the identity Launchpad uses
      launchpad-runtime   the identity your apps run as
  - grants the policy's roles (project scope) for this compute type and for every other
    compute type the project already serves (recorded on launchpad-deployer's description),
    and removes any other role from those two accounts
  - lets launchpad-deployer act as launchpad-runtime, and no other service account
  - reports the project to Launchpad (onboarding token, or a script API key for a refresh)

No service account key is created. Nothing is deleted except stale roles on the two
Launchpad service accounts.

Options:
  --dry-run   Show every change without making it. No callback.
  --mock      Demo mode: no gcloud calls at all; reports a simulated connection. Only a demo
              Launchpad accepts it; production refuses mock runs.

Environment variables (the dashboard's command sets these for you):
  LAUNCHPAD_INFRA_ID               Infrastructure id. Required for the callback.
  LAUNCHPAD_CALLBACK_URL           Launchpad callback URL. Required for the callback.
  LAUNCHPAD_ONBOARDING_TOKEN       Single-use token for the first connection.
  LAUNCHPAD_API_KEY                Script API key, for a policy refresh after the first connection.
  LAUNCHPAD_COMPUTE_TYPE           "cloud_run" (default), "gke_autopilot" or "gce".
  LAUNCHPAD_REGION                 Region your infrastructure lives in (informational).
  LAUNCHPAD_GCP_PROJECT_ID         Project the infrastructure was created for (the dashboard sets it).
                                   The script works on this project, whatever gcloud's active one is.
  LAUNCHPAD_PROJECT_ID             Same as LAUNCHPAD_GCP_PROJECT_ID. Default: the active gcloud project.
  LAUNCHPAD_EXPECTED_PROJECT_ID    Abort before changing anything if the project differs.
  LAUNCHPAD_DRY_RUN=1              Same as --dry-run.
  LAUNCHPAD_MOCK=1                 Same as --mock.

To undo (removes Launchpad's access; your apps and data in the project are not touched):
  gcloud iam service-accounts delete launchpad-deployer@PROJECT_ID.iam.gserviceaccount.com --project PROJECT_ID
  gcloud iam service-accounts delete launchpad-runtime@PROJECT_ID.iam.gserviceaccount.com --project PROJECT_ID
  Deleting the accounts also ends their role bindings. Enabled APIs stay enabled; disable
  them in the console if you want to.
USAGE
  exit 0
fi

# The whole script lives in main, called on the last line, so a download cut off mid-stream
# (`curl | bash`) fails to parse and runs nothing.
main() {

DRY_RUN="${LAUNCHPAD_DRY_RUN:-0}"
MOCK_MODE="${LAUNCHPAD_MOCK:-0}"
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --mock) MOCK_MODE=1 ;;
    *) _fail "Unknown option: $arg (try --help)" ;;
  esac
done
COMPUTE_TYPE="${LAUNCHPAD_COMPUTE_TYPE:-cloud_run}"
LAUNCHPAD_PROJECT_ID="${LAUNCHPAD_PROJECT_ID:-${LAUNCHPAD_GCP_PROJECT_ID:-}}"
LAUNCHPAD_EXPECTED_PROJECT_ID="${LAUNCHPAD_EXPECTED_PROJECT_ID:-${LAUNCHPAD_GCP_PROJECT_ID:-}}"

# BEGIN GENERATED: gcp-policy — source: deployment-services/infrastructure-service/api/cloud_providers/gcp/policy.json
POLICY_VERSION=2
DEPLOYER_SA_ID="launchpad-deployer"
DEPLOYER_SA_NAME="Launchpad deployer"
RUNTIME_SA_ID="launchpad-runtime"
RUNTIME_SA_NAME="Launchpad workloads"
REQUIRED_APIS="artifactregistry.googleapis.com cloudresourcemanager.googleapis.com compute.googleapis.com iam.googleapis.com logging.googleapis.com monitoring.googleapis.com redis.googleapis.com servicenetworking.googleapis.com sqladmin.googleapis.com"
DEPLOYER_ROLES_ON_RUNTIME_SA="roles/iam.serviceAccountUser"
COMPUTE_TYPES="gke_autopilot cloud_run gce"
# shellcheck disable=SC2034  # read by name, per compute type
{
DEPLOYER_ROLES_GKE_AUTOPILOT="roles/artifactregistry.admin roles/cloudsql.admin roles/compute.networkAdmin roles/container.admin roles/logging.viewer roles/monitoring.viewer roles/redis.admin roles/servicenetworking.networksAdmin"
COMPUTE_ROLES_GKE_AUTOPILOT="roles/container.admin"
RUNTIME_ROLES_GKE_AUTOPILOT="roles/artifactregistry.reader roles/cloudsql.client roles/container.defaultNodeServiceAccount roles/logging.logWriter roles/monitoring.metricWriter"
DEPLOYER_ROLES_CLOUD_RUN="roles/artifactregistry.admin roles/cloudsql.admin roles/compute.networkAdmin roles/logging.viewer roles/monitoring.viewer roles/redis.admin roles/run.admin roles/servicenetworking.networksAdmin"
COMPUTE_ROLES_CLOUD_RUN="roles/run.admin"
RUNTIME_ROLES_CLOUD_RUN="roles/artifactregistry.reader roles/cloudsql.client roles/logging.logWriter roles/monitoring.metricWriter"
DEPLOYER_ROLES_GCE="roles/artifactregistry.admin roles/cloudsql.admin roles/compute.instanceAdmin.v1 roles/compute.networkAdmin roles/compute.securityAdmin roles/logging.viewer roles/monitoring.viewer roles/redis.admin roles/servicenetworking.networksAdmin"
COMPUTE_ROLES_GCE="roles/compute.instanceAdmin.v1 roles/compute.securityAdmin"
RUNTIME_ROLES_GCE="roles/artifactregistry.reader roles/cloudsql.client roles/logging.logWriter roles/monitoring.metricWriter"
}
# END GENERATED

_known_compute_type "$COMPUTE_TYPE" \
  || _fail "LAUNCHPAD_COMPUTE_TYPE must be one of: ${COMPUTE_TYPES// /, } (got '$COMPUTE_TYPE')."

_callback_url_ok() {
  local url="$1" rest authority host port=""
  case "$url" in https://?*) return 0 ;; esac
  rest="${url#http://}"
  [ "$rest" != "$url" ] || return 1
  authority="${rest%%/*}"
  host="${authority%%:*}"
  [ "$host" = "$authority" ] || port="${authority#*:}"
  case "$host" in localhost|127.0.0.1) ;; *) return 1 ;; esac
  [ -z "$port" ] || [[ "$port" =~ ^[0-9]+$ ]]
}

CALLBACK_CONFIGURED=0
if [ -n "${LAUNCHPAD_INFRA_ID:-}${LAUNCHPAD_CALLBACK_URL:-}${LAUNCHPAD_ONBOARDING_TOKEN:-}${LAUNCHPAD_API_KEY:-}" ]; then
  CALLBACK_CONFIGURED=1
  [ -n "${LAUNCHPAD_INFRA_ID:-}" ] || _fail "LAUNCHPAD_INFRA_ID is missing. Copy the full command from the dashboard again."
  [ -n "${LAUNCHPAD_CALLBACK_URL:-}" ] || _fail "LAUNCHPAD_CALLBACK_URL is missing. Copy the full command from the dashboard again."
  [ -n "${LAUNCHPAD_ONBOARDING_TOKEN:-}${LAUNCHPAD_API_KEY:-}" ] \
    || _fail "Neither LAUNCHPAD_ONBOARDING_TOKEN nor LAUNCHPAD_API_KEY is set. Copy the full command from the dashboard again."
  _callback_url_ok "$LAUNCHPAD_CALLBACK_URL" \
    || _fail "LAUNCHPAD_CALLBACK_URL must be https, or http://localhost / http://127.0.0.1 (got '$LAUNCHPAD_CALLBACK_URL')."
  command -v curl >/dev/null 2>&1 || _fail "curl is required to report back to Launchpad."
fi

if [ "$MOCK_MODE" = "1" ]; then
  PROJECT_ID="${LAUNCHPAD_PROJECT_ID:-}"
  [ -n "$PROJECT_ID" ] || _fail "Mock mode needs LAUNCHPAD_GCP_PROJECT_ID (the project id the infrastructure was created with)."
  _sum() { printf '%s' "$1" | cksum | cut -d' ' -f1; }
  _a="$(_sum "$PROJECT_ID")"
  _b="$(_sum "$PROJECT_ID.number")"
  PROJECT_NUMBER="$(printf '%d%06d%05d' $((_a % 9 + 1)) $((_a % 1000000)) $((_b % 100000)))"
else
  command -v gcloud >/dev/null 2>&1 \
    || _fail "gcloud is not installed. Open Cloud Shell (https://shell.cloud.google.com) and run the command there."
  ACTIVE_ACCOUNT="$(gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null | head -1 || true)"
  [ -n "$ACTIVE_ACCOUNT" ] || _fail "gcloud is not signed in. Run: gcloud auth login"
  PROJECT_ID="${LAUNCHPAD_PROJECT_ID:-$(gcloud config get-value project 2>/dev/null || true)}"
  [ -n "$PROJECT_ID" ] || _fail "No project selected. Run: gcloud config set project YOUR_PROJECT_ID (or set LAUNCHPAD_PROJECT_ID)."
  PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)' 2>/dev/null || true)"
  [ -n "$PROJECT_NUMBER" ] \
    || _fail "Cannot read project '$PROJECT_ID' as $ACTIVE_ACCOUNT. Check the project id and that you have access to it."
fi

if [ -n "${LAUNCHPAD_EXPECTED_PROJECT_ID:-}" ] && [ "$PROJECT_ID" != "$LAUNCHPAD_EXPECTED_PROJECT_ID" ]; then
  _fail "This infrastructure was created for project '$LAUNCHPAD_EXPECTED_PROJECT_ID', but the active project is '$PROJECT_ID'. Nothing was changed. Run: gcloud config set project $LAUNCHPAD_EXPECTED_PROJECT_ID"
fi

DEPLOYER_EMAIL="${DEPLOYER_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
RUNTIME_EMAIL="${RUNTIME_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"

echo "Launchpad: connect Google Cloud project"
echo "  Project:          $PROJECT_ID"
echo "  Compute:          $COMPUTE_TYPE"
echo "  Policy version:   $POLICY_VERSION"
echo "  Service accounts: $DEPLOYER_EMAIL"
echo "                    $RUNTIME_EMAIL"
[ "$MOCK_MODE" = "1" ] && echo "  Mode:             MOCK (demo; no gcloud calls)"
[ "$DRY_RUN" = "1" ] && echo "  Mode:             DRY RUN (no changes, no callback)"
echo ""

if [ "$MOCK_MODE" != "1" ]; then
  _step "Enabling APIs"
  # shellcheck disable=SC2086
  _run gcloud services enable $REQUIRED_APIS --project "$PROJECT_ID" --quiet

  _step "Service accounts"
  _ensure_service_account "$DEPLOYER_SA_ID" "$DEPLOYER_SA_NAME"
  _ensure_service_account "$RUNTIME_SA_ID" "$RUNTIME_SA_NAME"

  # Every infrastructure in this project shares launchpad-deployer, so it holds the grants of
  # every compute type the project serves. Granting only this run's type would strip the
  # roles another infrastructure here still needs.
  _step "Compute types served by $DEPLOYER_SA_ID"
  DEPLOYER_CURRENT_ROLES="$(_current_project_roles "$DEPLOYER_EMAIL")"
  SERVED_COMPUTE_TYPES="$(_served_compute_types)"
  echo "    ${SERVED_COMPUTE_TYPES// /, }"
  _run gcloud iam service-accounts update "$DEPLOYER_EMAIL" --project "$PROJECT_ID" \
    --description "${SERVED_TYPES_PREFIX}${SERVED_COMPUTE_TYPES// /+}" --quiet
  DEPLOYER_ROLES="$(_roles_for DEPLOYER_ROLES "$SERVED_COMPUTE_TYPES")"
  RUNTIME_ROLES="$(_roles_for RUNTIME_ROLES "$SERVED_COMPUTE_TYPES")"

  _step "Roles for $DEPLOYER_SA_ID"
  _converge_project_roles "$DEPLOYER_EMAIL" "$DEPLOYER_ROLES"
  _step "Roles for $RUNTIME_SA_ID"
  _converge_project_roles "$RUNTIME_EMAIL" "$RUNTIME_ROLES"

  _step "Let $DEPLOYER_SA_ID run workloads as $RUNTIME_SA_ID (and nothing else)"
  for role in $DEPLOYER_ROLES_ON_RUNTIME_SA; do
    _run gcloud iam service-accounts add-iam-policy-binding "$RUNTIME_EMAIL" \
      --project "$PROJECT_ID" --member "serviceAccount:$DEPLOYER_EMAIL" --role "$role" --quiet
  done
fi

if [ "$DRY_RUN" = "1" ]; then
  echo ""
  echo "Dry run finished. Nothing was changed and Launchpad was not contacted."
  exit 0
fi

if [ "$CALLBACK_CONFIGURED" != "1" ]; then
  _print_done
  echo "LAUNCHPAD_INFRA_ID and LAUNCHPAD_CALLBACK_URL are not set, so Launchpad was not told."
  echo "Run the command from the dashboard to finish connecting."
  exit 0
fi

_post_callback
}

########################################
# HELPERS
########################################

_fail() {
  echo "" >&2
  echo "ERROR: $*" >&2
  echo "Launchpad setup did not finish. Nothing after this point was changed." >&2
  exit 1
}

_step() {
  echo "==> $*"
}

_run() {
  if [ "$DRY_RUN" = "1" ]; then
    echo "    would run: $*"
    return 0
  fi
  local out
  if ! out="$("$@" 2>&1)"; then
    echo "" >&2
    echo "ERROR: this command failed:" >&2
    echo "    $*" >&2
    printf '%s\n' "$out" | sed 's/^/    /' >&2
    case "$out" in
      *PERMISSION_DENIED*|*"does not have"*|*"Permission"*)
        echo "You need Owner on the project, or Project IAM Admin + Service Usage Admin + Service Account Admin." >&2 ;;
      *BILLING*|*"billing"*)
        echo "Enable billing on the project (https://console.cloud.google.com/billing), then run the command again." >&2 ;;
    esac
    echo "Everything done so far is safe to keep; fix the cause and run the same command again." >&2
    exit 1
  fi
}

_ensure_service_account() {
  local id="$1" name="$2" email="$1@${PROJECT_ID}.iam.gserviceaccount.com"
  if gcloud iam service-accounts describe "$email" --project "$PROJECT_ID" >/dev/null 2>&1; then
    echo "    $email exists"
  else
    _run gcloud iam service-accounts create "$id" --project "$PROJECT_ID" --display-name "$name" --quiet
  fi
}

SERVED_TYPES_PREFIX="launchpad:compute-types="

_known_compute_type() {
  case " $COMPUTE_TYPES " in *" $1 "*) return 0 ;; esac
  return 1
}

_upper() {
  printf '%s' "$1" | tr '[:lower:]' '[:upper:]'
}

_current_project_roles() {
  gcloud projects get-iam-policy "$PROJECT_ID" --flatten='bindings[].members' \
    --filter="bindings.members:serviceAccount:$1" --format='value(bindings.role)' 2>/dev/null || true
}

# This run's compute type, the types recorded on the deployer's description by earlier runs,
# and (for a deployer onboarded before that record existed) every type whose own roles it holds.
_served_compute_types() {
  local recorded type var role served="$COMPUTE_TYPE"
  recorded="$(gcloud iam service-accounts describe "$DEPLOYER_EMAIL" --project "$PROJECT_ID" \
    --format='value(description)' 2>/dev/null || true)"
  case "$recorded" in
    *"$SERVED_TYPES_PREFIX"*) recorded="${recorded##*"$SERVED_TYPES_PREFIX"}"; recorded="${recorded%%[!a-z0-9_+]*}" ;;
    *) recorded="" ;;
  esac
  for type in $COMPUTE_TYPES; do
    case "+$recorded+" in *"+$type+"*) served="$served $type"; continue ;; esac
    var="COMPUTE_ROLES_$(_upper "$type")"
    for role in ${!var}; do
      if grep -qxF "$role" <<<"$DEPLOYER_CURRENT_ROLES"; then served="$served $type"; break; fi
    done
  done
  tr ' ' '\n' <<<"$served" | sort -u | tr '\n' ' ' | sed 's/ $//'
}

_roles_for() {
  local kind="$1" type var out=""
  for type in $2; do
    var="${kind}_$(_upper "$type")"
    out="$out ${!var}"
  done
  tr ' ' '\n' <<<"$out" | grep -v '^$' | sort -u | tr '\n' ' ' | sed 's/ $//'
}

_converge_project_roles() {
  local email="$1" wanted="$2" current role
  current="$(_current_project_roles "$email")"
  for role in $wanted; do
    if grep -qxF "$role" <<<"$current"; then
      echo "    $role already granted"
    else
      _run gcloud projects add-iam-policy-binding "$PROJECT_ID" \
        --member "serviceAccount:$email" --role "$role" --condition=None --quiet
    fi
  done
  for role in $current; do
    if ! grep -qxF "$role" <<<"${wanted// /$'\n'}"; then
      echo "    removing $role (no longer in the Launchpad policy)"
      _run gcloud projects remove-iam-policy-binding "$PROJECT_ID" \
        --member "serviceAccount:$email" --role "$role" --all --quiet
    fi
  done
}

_print_done() {
  echo ""
  echo "Done. Project $PROJECT_ID is set up for Launchpad (policy v$POLICY_VERSION)."
  echo "To undo later: delete $DEPLOYER_EMAIL and $RUNTIME_EMAIL (see --help)."
  echo ""
}

_json_escape() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
}

_post_callback() {
  local resp payload code body mock_json=false kind
  [ "$MOCK_MODE" = "1" ] && mock_json=true
  WORK_DIR="$(umask 077; mktemp -d)"
  trap 'rm -rf "$WORK_DIR"' EXIT
  payload="$WORK_DIR/payload.json"
  resp="$WORK_DIR/response"
  if [ -n "${LAUNCHPAD_ONBOARDING_TOKEN:-}" ]; then
    kind="onboarding"
    printf '{"infra_id":"%s","onboarding_token":"%s","provider":"gcp","account_id":"%s","identity":{"project_id":"%s","project_number":"%s","service_account_email":"%s"},"policy_version":%s,"mock":%s}' \
      "$(_json_escape "$LAUNCHPAD_INFRA_ID")" "$(_json_escape "$LAUNCHPAD_ONBOARDING_TOKEN")" \
      "$(_json_escape "$PROJECT_ID")" "$(_json_escape "$PROJECT_ID")" "$(_json_escape "$PROJECT_NUMBER")" \
      "$(_json_escape "$DEPLOYER_EMAIL")" "$POLICY_VERSION" "$mock_json" > "$payload"
    echo "Reporting the connection to Launchpad..."
    code="$(curl -sS -o "$resp" -w '%{http_code}' --connect-timeout 5 --max-time 30 -X POST "$LAUNCHPAD_CALLBACK_URL" \
      -H 'Content-Type: application/json' -d @"$payload" || true)"
  else
    kind="policy-refresh"
    printf '{"infra_id":"%s","provider":"gcp","account_id":"%s","caller_arn":"%s","script":"create_gcp_service_account.sh","policy_version":%s,"mock":%s}' \
      "$(_json_escape "$LAUNCHPAD_INFRA_ID")" "$(_json_escape "$PROJECT_ID")" \
      "$(_json_escape "${ACTIVE_ACCOUNT:-mock}")" "$POLICY_VERSION" "$mock_json" > "$payload"
    headers="$WORK_DIR/headers"
    (umask 077; printf 'X-API-Key: %s\n' "$LAUNCHPAD_API_KEY" > "$headers")
    echo "Reporting the policy refresh to Launchpad..."
    code="$(curl -sS -o "$resp" -w '%{http_code}' --connect-timeout 5 --max-time 15 -X POST "$LAUNCHPAD_CALLBACK_URL" \
      -H 'Content-Type: application/json' -H @"$headers" -d @"$payload" || true)"
  fi
  code="${code:-000}"
  body="$(cat "$resp" 2>/dev/null || true)"
  echo "Callback HTTP status: $code"
  case "$code" in
    200|201|202)
      _print_done
      if [ "$kind" = "onboarding" ]; then
        echo "Launchpad is connected. Go back to the dashboard: it moves on to provisioning by itself."
      else
        echo "Refresh recorded. Deploys can continue."
      fi
      return 0
      ;;
  esac
  _explain_callback_failure "$kind" "$code" "$body"
  exit 1
}

_explain_callback_failure() {
  local kind="$1" code="$2" body="$3" message
  message="$(printf '%s' "$body" | sed -n 's/.*"error"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p')"
  echo "" >&2
  echo "ERROR: Launchpad did not accept the $kind callback (HTTP $code)." >&2
  [ "$MOCK_MODE" = "1" ] || echo "       The service accounts and roles are in place; only the report to Launchpad failed." >&2
  case "$code" in
    000) echo "       Could not reach $LAUNCHPAD_CALLBACK_URL. Check your connection and run the same command again." >&2 ;;
    429) echo "       Too many attempts. Wait a few minutes, then run the same command again." >&2 ;;
    *)
      if [ -n "$message" ]; then
        echo "       $message" >&2
      else
        echo "       Response: $body" >&2
      fi
      case "$body" in
        *expired*|*"already used"*|*"Invalid onboarding token"*)
          echo "       Open the infrastructure in the dashboard, click Show setup command, and run the new command." >&2 ;;
      esac
      ;;
  esac
}

main "$@"
