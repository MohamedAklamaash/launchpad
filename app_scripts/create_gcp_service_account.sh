#!/bin/bash
set -euo pipefail

########################################
# USAGE
########################################

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  cat <<'USAGE'
Usage: create_gcp_service_account.sh [--dry-run] [--mock] [--undo [--all]]

Connects one Google Cloud project to Launchpad. Run it in Cloud Shell (or anywhere `gcloud`
is signed in) as someone who can manage IAM in the project (Owner, or Project IAM Admin +
Service Usage Admin + Service Account Admin, plus Role Administrator for a Compute Engine
infrastructure).

Safe to run repeatedly. Every run converges the project to the current Launchpad policy:
  - enables the Google APIs Launchpad needs
  - creates three service accounts if missing:
      launchpad-deployer  the identity Launchpad uses
      launchpad-runtime   the identity your apps run as
      launchpad-builder   the identity Cloud Build runs your image builds as (logs, read the
                          build source bucket, push to the infrastructure's repository only)
  - grants the policy's roles (project scope) for this compute type and for every other
    compute type the project already serves (recorded on launchpad-deployer's description),
    and removes any other role from those two accounts
  - for a Compute Engine (Docker host) infrastructure, creates or updates the project custom
    role launchpadGceDeployer and binds it with an IAM condition, so it reaches only VMs,
    disks and firewall rules whose names start with lp-
  - lets launchpad-deployer act as launchpad-runtime, and no other service account
  - keyless access (when LAUNCHPAD_OIDC_ISSUER is set, as the dashboard does): a workload
    identity pool "launchpad" with one OIDC provider for this infrastructure that trusts
    Launchpad's issuer only for the subject infra:<infrastructure id>, and lets exactly that
    subject impersonate launchpad-deployer
  - creates the Terraform state bucket lp-tfstate-<hash of the project id> (uniform access,
    public access prevented, versioned) and lets launchpad-deployer use only that bucket
  - creates the build source bucket lp-build-<hash of the project id> (objects deleted after
    a day); launchpad-deployer may upload to it and launchpad-builder may read it
  - reports the project to Launchpad (onboarding token, or a script API key for a refresh)

No service account key is created. Nothing is deleted except stale roles on the two
Launchpad service accounts. Before any change, a read-only preflight checks billing, the
organization policies that would block the provider or the region, and the APIs.

Options:
  --dry-run   Show every change without making it. No callback.
  --mock      Demo mode: no gcloud calls at all; reports a simulated connection. Only a demo
              Launchpad accepts it; production refuses mock runs.
  --undo      Remove Launchpad's access for this infrastructure (LAUNCHPAD_INFRA_ID): its
              workload identity provider and its impersonation binding. When no other
              infrastructure's provider is left (or with --all), also the pool, both service
              accounts and the custom role. Destroy the infrastructure in Launchpad first, while
              Launchpad can still clean up. The state bucket is kept (it may hold state); the
              command to delete it is printed. Never contacts Launchpad.

Environment variables (the dashboard's command sets these for you):
  LAUNCHPAD_INFRA_ID               Infrastructure id. Required for the callback.
  LAUNCHPAD_CALLBACK_URL           Launchpad callback URL. Required for the callback.
  LAUNCHPAD_ONBOARDING_TOKEN       Single-use token for the first connection.
  LAUNCHPAD_API_KEY                Script API key, for a policy refresh after the first connection.
  LAUNCHPAD_COMPUTE_TYPE           "cloud_run" (default), "gke_autopilot" or "gce".
  LAUNCHPAD_REGION                 Region your infrastructure lives in; the state bucket is created there.
  LAUNCHPAD_OIDC_ISSUER            Launchpad's OIDC issuer, for keyless access (the dashboard sets it).
  LAUNCHPAD_SKIP_PREFLIGHT=1       Skip the read-only project preflight.
  LAUNCHPAD_PREFLIGHT_ONLY=1       Run only the preflight and stop before any change.
  LAUNCHPAD_GCP_PROJECT_ID         Project the infrastructure was created for (the dashboard sets it).
                                   The script works on this project, whatever gcloud's active one is.
  LAUNCHPAD_PROJECT_ID             Same as LAUNCHPAD_GCP_PROJECT_ID. Default: the active gcloud project.
  LAUNCHPAD_EXPECTED_PROJECT_ID    Abort before changing anything if the project differs.
  LAUNCHPAD_DRY_RUN=1              Same as --dry-run.
  LAUNCHPAD_MOCK=1                 Same as --mock.
  LAUNCHPAD_UNDO=1                 Same as --undo (the dashboard's Disconnect command sets it).

To undo (removes Launchpad's access; your apps and data in the project are not touched), run
this script with --undo, or by hand:
  gcloud iam workload-identity-pools providers delete PROVIDER --workload-identity-pool launchpad \
    --location global --project PROJECT_ID          (ends keyless access for one infrastructure)
  gcloud iam service-accounts delete launchpad-deployer@PROJECT_ID.iam.gserviceaccount.com --project PROJECT_ID
  gcloud iam service-accounts delete launchpad-runtime@PROJECT_ID.iam.gserviceaccount.com --project PROJECT_ID
  Deleting the accounts also ends their role bindings. Deleted pools and providers stay
  recoverable for 30 days (a re-run of this script restores them). Enabled APIs and the
  state bucket stay; delete them in the console if you want to.
USAGE
  exit 0
fi

# The whole script lives in main, called on the last line, so a download cut off mid-stream
# (`curl | bash`) fails to parse and runs nothing.
main() {

DRY_RUN="${LAUNCHPAD_DRY_RUN:-0}"
MOCK_MODE="${LAUNCHPAD_MOCK:-0}"
UNDO="${LAUNCHPAD_UNDO:-0}"
UNDO_ALL=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --mock) MOCK_MODE=1 ;;
    --undo) UNDO=1 ;;
    --all) UNDO_ALL=1 ;;
    *) _fail "Unknown option: $arg (try --help)" ;;
  esac
done
[ "$UNDO_ALL" = 0 ] || [ "$UNDO" = 1 ] || _fail "--all only goes with --undo."
[ "$UNDO" = 0 ] || [ "$MOCK_MODE" = 0 ] || _fail "--undo has nothing to do in mock mode."
COMPUTE_TYPE="${LAUNCHPAD_COMPUTE_TYPE:-cloud_run}"
LAUNCHPAD_PROJECT_ID="${LAUNCHPAD_PROJECT_ID:-${LAUNCHPAD_GCP_PROJECT_ID:-}}"
LAUNCHPAD_EXPECTED_PROJECT_ID="${LAUNCHPAD_EXPECTED_PROJECT_ID:-${LAUNCHPAD_GCP_PROJECT_ID:-}}"
REGION="${LAUNCHPAD_REGION:-us-central1}"
OIDC_ISSUER="${LAUNCHPAD_OIDC_ISSUER:-}"
KEYLESS=0
if [ "$UNDO" = 1 ]; then
  [ "$UNDO_ALL" = 1 ] || [[ "${LAUNCHPAD_INFRA_ID:-}" =~ ^[0-9a-fA-F-]{36}$ ]] \
    || _fail "--undo needs LAUNCHPAD_INFRA_ID (the infrastructure to disconnect), or --all for every Launchpad infrastructure in the project."
  [ -z "${LAUNCHPAD_INFRA_ID:-}" ] || KEYLESS=1
  OIDC_ISSUER=""
elif [ -n "$OIDC_ISSUER" ]; then
  KEYLESS=1
  [[ "$OIDC_ISSUER" =~ ^https://[a-z0-9.-]+$ ]] \
    || _fail "LAUNCHPAD_OIDC_ISSUER must be https://<Launchpad host>, with no path (got '$OIDC_ISSUER')."
  [[ "${LAUNCHPAD_INFRA_ID:-}" =~ ^[0-9a-fA-F-]{36}$ ]] \
    || _fail "Keyless access needs LAUNCHPAD_INFRA_ID (the infrastructure id). Copy the full command from the dashboard again."
fi
[[ "$REGION" =~ ^[a-z]+-[a-z]+[0-9]+$ ]] || _fail "LAUNCHPAD_REGION '$REGION' is not a Google Cloud region."
PREFLIGHT_VERSION=1

# BEGIN GENERATED: gcp-policy — source: deployment-services/infrastructure-service/api/cloud_providers/gcp/policy.json
POLICY_VERSION=7
DEPLOYER_SA_ID="launchpad-deployer"
DEPLOYER_SA_NAME="Launchpad deployer"
RUNTIME_SA_ID="launchpad-runtime"
RUNTIME_SA_NAME="Launchpad workloads"
BUILDER_SA_ID="launchpad-builder"
BUILDER_SA_NAME="Launchpad image builder"
BUILDER_PROJECT_ROLES="roles/logging.logWriter"
DEPLOYER_ROLES_ON_BUILDER_SA="roles/iam.serviceAccountUser"
BUILD_BUCKET_PREFIX="lp-build-"
BUILD_BUCKET_HASH_LENGTH=20
BUILD_BUCKET_LIFECYCLE_DAYS=1
DEPLOYER_BUILD_BUCKET_ROLES="roles/storage.objectCreator"
BUILDER_BUILD_BUCKET_ROLES="roles/storage.objectViewer"
REQUIRED_APIS="artifactregistry.googleapis.com cloudbuild.googleapis.com cloudresourcemanager.googleapis.com compute.googleapis.com iam.googleapis.com iamcredentials.googleapis.com logging.googleapis.com monitoring.googleapis.com redis.googleapis.com secretmanager.googleapis.com servicenetworking.googleapis.com sqladmin.googleapis.com storage.googleapis.com sts.googleapis.com"
DEPLOYER_ROLES_ON_RUNTIME_SA="roles/iam.serviceAccountUser"
COMPUTE_TYPES="gke_autopilot cloud_run gce"
WIF_POOL_ID="launchpad"
WIF_POOL_DISPLAY_NAME="Launchpad"
WIF_PROVIDER_PREFIX="lp-"
WIF_PROVIDER_HASH_LENGTH=24
WIF_SUBJECT_PREFIX="infra:"
WIF_ATTRIBUTE_MAPPING="google.subject=assertion.sub"
STATE_BUCKET_PREFIX="lp-tfstate-"
STATE_BUCKET_HASH_LENGTH=20
STATE_BUCKET_ROLES="roles/storage.legacyBucketReader roles/storage.objectAdmin"
PROJECT_PLACEHOLDER="__LAUNCHPAD_PROJECT_ID__"
CUSTOM_ROLES="launchpadGceDeployer"
CONDITIONED_ROLES="roles/secretmanager.admin=launchpad_secrets roles/secretmanager.secretAccessor=launchpad_secrets projects/__LAUNCHPAD_PROJECT_ID__/roles/launchpadGceDeployer=launchpad_named_compute"
# shellcheck disable=SC2034  # read by name, per compute type
{
CUSTOM_ROLE_LAUNCHPADGCEDEPLOYER_TITLE="Launchpad Docker host deployer"
CUSTOM_ROLE_LAUNCHPADGCEDEPLOYER_DESCRIPTION="Created by create_gcp_service_account.sh. Bound to launchpad-deployer only for lp-* VMs, disks and firewall rules."
CUSTOM_ROLE_LAUNCHPADGCEDEPLOYER_PERMISSIONS="compute.addresses.use,compute.disks.create,compute.disks.delete,compute.disks.get,compute.disks.resize,compute.disks.setLabels,compute.disks.use,compute.firewalls.create,compute.firewalls.delete,compute.firewalls.get,compute.firewalls.update,compute.globalOperations.get,compute.images.useReadOnly,compute.instances.create,compute.instances.delete,compute.instances.get,compute.instances.getSerialPortOutput,compute.instances.reset,compute.instances.setLabels,compute.instances.setMachineType,compute.instances.setMetadata,compute.instances.setServiceAccount,compute.instances.setShieldedInstanceIntegrityPolicy,compute.instances.setTags,compute.instances.start,compute.instances.stop,compute.instances.update,compute.instances.updateShieldedInstanceConfig,compute.machineTypes.get,compute.networks.updatePolicy,compute.subnetworks.use,compute.subnetworks.useExternalIp,compute.zoneOperations.get,compute.zones.get"
CONDITION_LAUNCHPAD_NAMED_COMPUTE=$(cat <<'JSON'
{
  "title": "launchpad-named-compute-v3",
  "description": "Only VMs, disks and firewall rules named lp-*; other resource types the role's permissions name (operations, zones, subnetworks) pass.",
  "expression": "(resource.type == 'compute.googleapis.com/Instance' && resource.name.extract('/instances/{name}').startsWith('lp-')) || (resource.type == 'compute.googleapis.com/Disk' && resource.name.extract('/disks/{name}').startsWith('lp-')) || (resource.type == 'compute.googleapis.com/Firewall' && resource.name.extract('/firewalls/{name}').startsWith('lp-')) || (resource.type != 'compute.googleapis.com/Instance' && resource.type != 'compute.googleapis.com/Disk' && resource.type != 'compute.googleapis.com/Firewall')"
}
JSON
)
CONDITION_LAUNCHPAD_SECRETS=$(cat <<'JSON'
{
  "title": "launchpad-secrets-v6",
  "description": "Only secrets (and their versions) whose names start with lp-; other resource types the role's permissions name (the project, for creating a secret) pass.",
  "expression": "(resource.type == 'secretmanager.googleapis.com/Secret' && resource.name.extract('/secrets/{name}').startsWith('lp-')) || (resource.type == 'secretmanager.googleapis.com/SecretVersion' && resource.name.extract('/secrets/{name}/').startsWith('lp-')) || (resource.type != 'secretmanager.googleapis.com/Secret' && resource.type != 'secretmanager.googleapis.com/SecretVersion')"
}
JSON
)
DEPLOYER_ROLES_GKE_AUTOPILOT="roles/artifactregistry.admin roles/cloudbuild.builds.editor roles/cloudsql.admin roles/compute.networkAdmin roles/container.admin roles/container.clusterViewer roles/iam.workloadIdentityPoolViewer roles/logging.viewer roles/monitoring.viewer roles/redis.admin roles/run.viewer roles/secretmanager.admin roles/servicenetworking.networksAdmin"
COMPUTE_ROLES_GKE_AUTOPILOT="roles/container.admin"
RUNTIME_ROLES_GKE_AUTOPILOT="roles/artifactregistry.reader roles/cloudsql.client roles/container.defaultNodeServiceAccount roles/logging.logWriter roles/monitoring.metricWriter roles/secretmanager.secretAccessor"
DEPLOYER_ROLES_CLOUD_RUN="roles/artifactregistry.admin roles/cloudbuild.builds.editor roles/cloudsql.admin roles/compute.networkAdmin roles/container.clusterViewer roles/iam.workloadIdentityPoolViewer roles/logging.viewer roles/monitoring.viewer roles/redis.admin roles/run.admin roles/run.viewer roles/secretmanager.admin roles/servicenetworking.networksAdmin"
COMPUTE_ROLES_CLOUD_RUN="roles/run.admin"
RUNTIME_ROLES_CLOUD_RUN="roles/artifactregistry.reader roles/cloudsql.client roles/logging.logWriter roles/monitoring.metricWriter roles/secretmanager.secretAccessor"
DEPLOYER_ROLES_GCE="projects/__LAUNCHPAD_PROJECT_ID__/roles/launchpadGceDeployer roles/artifactregistry.admin roles/cloudbuild.builds.editor roles/cloudsql.admin roles/compute.networkAdmin roles/container.clusterViewer roles/iam.workloadIdentityPoolViewer roles/logging.viewer roles/monitoring.viewer roles/redis.admin roles/run.viewer roles/secretmanager.admin roles/servicenetworking.networksAdmin"
COMPUTE_ROLES_GCE="projects/__LAUNCHPAD_PROJECT_ID__/roles/launchpadGceDeployer"
RUNTIME_ROLES_GCE="roles/artifactregistry.reader roles/cloudsql.client roles/logging.logWriter roles/monitoring.metricWriter roles/secretmanager.secretAccessor"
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
if [ "$UNDO" = 0 ] && [ -n "${LAUNCHPAD_INFRA_ID:-}${LAUNCHPAD_CALLBACK_URL:-}${LAUNCHPAD_ONBOARDING_TOKEN:-}${LAUNCHPAD_API_KEY:-}" ]; then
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
BUILDER_EMAIL="${BUILDER_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
BUILD_BUCKET="${BUILD_BUCKET_PREFIX}$(_sha256 "$PROJECT_ID" | cut -c1-"$BUILD_BUCKET_HASH_LENGTH")"
STATE_BUCKET="${STATE_BUCKET_PREFIX}$(_sha256 "$PROJECT_ID" | cut -c1-"$STATE_BUCKET_HASH_LENGTH")"
POOL_NAME="projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${WIF_POOL_ID}"
PROVIDER_ID=""
PROVIDER_NAME=""
if [ "$KEYLESS" = "1" ]; then
  PROVIDER_ID="${WIF_PROVIDER_PREFIX}$(_sha256 "$LAUNCHPAD_INFRA_ID" | cut -c1-"$WIF_PROVIDER_HASH_LENGTH")"
  PROVIDER_NAME="${POOL_NAME}/providers/${PROVIDER_ID}"
  SUBJECT="${WIF_SUBJECT_PREFIX}${LAUNCHPAD_INFRA_ID}"
  PRINCIPAL="principal://iam.googleapis.com/${POOL_NAME}/subject/${SUBJECT}"
fi

if [ "$UNDO" = 1 ]; then
  _undo
  exit 0
fi

echo "Launchpad: connect Google Cloud project"
echo "  Project:          $PROJECT_ID"
echo "  Compute:          $COMPUTE_TYPE"
echo "  Policy version:   $POLICY_VERSION"
echo "  Service accounts: $DEPLOYER_EMAIL"
echo "                    $RUNTIME_EMAIL"
if [ "$KEYLESS" = "1" ]; then
  echo "  Keyless access:   pool $WIF_POOL_ID, provider $PROVIDER_ID (trusts $OIDC_ISSUER for $SUBJECT only)"
  echo "  State bucket:     gs://$STATE_BUCKET ($REGION)"
else
  echo "  Keyless access:   not set up (LAUNCHPAD_OIDC_ISSUER is not set); Launchpad cannot act in the project yet"
fi
[ "$MOCK_MODE" = "1" ] && echo "  Mode:             MOCK (demo; no gcloud calls)"
[ "$DRY_RUN" = "1" ] && echo "  Mode:             DRY RUN (no changes, no callback)"
echo ""

WORK_DIR="$(umask 077; mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

if [ "$MOCK_MODE" = "1" ]; then
  :
elif [ "${LAUNCHPAD_SKIP_PREFLIGHT:-}" = "1" ]; then
  echo "Project preflight skipped (LAUNCHPAD_SKIP_PREFLIGHT=1)."
else
  _preflight_gcp
fi
if [ "${LAUNCHPAD_PREFLIGHT_ONLY:-}" = "1" ]; then
  echo ""
  echo "LAUNCHPAD_PREFLIGHT_ONLY=1: stopping before any change. Nothing was changed in your project."
  exit 0
fi

if [ "$MOCK_MODE" != "1" ]; then
  _step "Enabling APIs"
  # shellcheck disable=SC2086
  _run gcloud services enable $REQUIRED_APIS --project "$PROJECT_ID" --quiet

  _step "Service accounts"
  _ensure_service_account "$DEPLOYER_SA_ID" "$DEPLOYER_SA_NAME"
  _ensure_service_account "$RUNTIME_SA_ID" "$RUNTIME_SA_NAME"
  _ensure_service_account "$BUILDER_SA_ID" "$BUILDER_SA_NAME"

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

  for role_id in $CUSTOM_ROLES; do
    case " $DEPLOYER_ROLES " in
      *" projects/$PROJECT_ID/roles/$role_id "*) _step "Custom role $role_id"; _ensure_custom_role "$role_id" ;;
    esac
  done

  _step "Roles for $DEPLOYER_SA_ID"
  _converge_project_roles "$DEPLOYER_EMAIL" "$DEPLOYER_ROLES"
  _step "Roles for $RUNTIME_SA_ID"
  _converge_project_roles "$RUNTIME_EMAIL" "$RUNTIME_ROLES"
  _step "Roles for $BUILDER_SA_ID"
  _converge_project_roles "$BUILDER_EMAIL" "$BUILDER_PROJECT_ROLES"

  _step "Let $DEPLOYER_SA_ID run workloads as $RUNTIME_SA_ID (and nothing else)"
  for role in $DEPLOYER_ROLES_ON_RUNTIME_SA; do
    _run gcloud iam service-accounts add-iam-policy-binding "$RUNTIME_EMAIL" \
      --project "$PROJECT_ID" --member "serviceAccount:$DEPLOYER_EMAIL" --role "$role" --quiet
  done

  _step "Let $DEPLOYER_SA_ID start builds as $BUILDER_SA_ID"
  for role in $DEPLOYER_ROLES_ON_BUILDER_SA; do
    _run gcloud iam service-accounts add-iam-policy-binding "$BUILDER_EMAIL" \
      --project "$PROJECT_ID" --member "serviceAccount:$DEPLOYER_EMAIL" --role "$role" --quiet
  done
  _step "Build source bucket gs://$BUILD_BUCKET"
  _ensure_build_bucket

  if [ "$KEYLESS" = "1" ]; then
    _step "Workload identity pool $WIF_POOL_ID"
    _ensure_pool
    _step "OIDC provider $PROVIDER_ID (trusts $OIDC_ISSUER for $SUBJECT only)"
    _ensure_provider
    _step "Let $SUBJECT (and nothing else from the pool) impersonate $DEPLOYER_SA_ID"
    _run gcloud iam service-accounts add-iam-policy-binding "$DEPLOYER_EMAIL" --project "$PROJECT_ID" \
      --member "$PRINCIPAL" --role roles/iam.workloadIdentityUser --quiet
    _step "Terraform state bucket gs://$STATE_BUCKET"
    _ensure_state_bucket
  fi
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
        echo "You need Owner on the project, or Project IAM Admin + Service Usage Admin + Service Account Admin (and Role Administrator for a Compute Engine infrastructure)." >&2 ;;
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

_resolve() {
  printf '%s' "${1//$PROJECT_PLACEHOLDER/$PROJECT_ID}"
}

# One line per binding: "role", or "role|condition title" for a conditional binding.
_current_bindings() {
  gcloud projects get-iam-policy "$PROJECT_ID" --flatten='bindings[].members' \
    --filter="bindings.members:serviceAccount:$1" \
    --format='value(bindings.role,bindings.condition.title)' 2>/dev/null \
    | sed -e 's/[[:space:]]*$//' -e 's/\t/|/' || true
}

_current_project_roles() {
  _current_bindings "$1" | cut -d'|' -f1
}

_condition_name() {
  local pair
  for pair in $CONDITIONED_ROLES; do
    if [ "$(_resolve "${pair%%=*}")" = "$1" ]; then printf '%s' "${pair#*=}"; return 0; fi
  done
  return 0
}

_binding_key() {
  local name var title
  name="$(_condition_name "$1")"
  if [ -z "$name" ]; then printf '%s' "$1"; return; fi
  var="CONDITION_$(_upper "$name")"
  title="$(printf '%s\n' "${!var}" | sed -n 's/^  "title": "\(.*\)",$/\1/p')"
  printf '%s|%s' "$1" "$title"
}

_ensure_custom_role() {
  local id="$1" key state title description permissions
  key="$(_upper "$id")"
  title="CUSTOM_ROLE_${key}_TITLE"; description="CUSTOM_ROLE_${key}_DESCRIPTION"; permissions="CUSTOM_ROLE_${key}_PERMISSIONS"
  state="$(gcloud iam roles describe "$id" --project "$PROJECT_ID" --format='value(deleted)' 2>/dev/null || echo missing)"
  if [ "$state" = "missing" ]; then
    _run gcloud iam roles create "$id" --project "$PROJECT_ID" --title "${!title}" \
      --description "${!description}" --permissions "${!permissions}" --stage GA --quiet
    return
  fi
  if [ "$state" = "True" ]; then _run gcloud iam roles undelete "$id" --project "$PROJECT_ID" --quiet; fi
  _run gcloud iam roles update "$id" --project "$PROJECT_ID" --title "${!title}" \
    --description "${!description}" --permissions "${!permissions}" --stage GA --quiet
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
      if grep -qxF "$(_resolve "$role")" <<<"$DEPLOYER_CURRENT_ROLES"; then served="$served $type"; break; fi
    done
  done
  tr ' ' '\n' <<<"$served" | sort -u | tr '\n' ' ' | sed 's/ $//'
}

_roles_for() {
  local kind="$1" type var out=""
  for type in $2; do
    var="${kind}_$(_upper "$type")"
    out="$out $(_resolve "${!var}")"
  done
  tr ' ' '\n' <<<"$out" | grep -v '^$' | sort -u | tr '\n' ' ' | sed 's/ $//'
}

_converge_project_roles() {
  local email="$1" wanted="$2" current key role name var file want_keys="" removed=""
  current="$(_current_bindings "$email")"
  for role in $wanted; do want_keys="$want_keys"$'\n'"$(_binding_key "$role")"; done
  while IFS= read -r key; do
    [ -n "$key" ] || continue
    grep -qxF "$key" <<<"$want_keys" && continue
    role="${key%%|*}"
    grep -qxF "$role" <<<"$removed" && continue
    echo "    removing $key (no longer in the Launchpad policy)"
    _run gcloud projects remove-iam-policy-binding "$PROJECT_ID" \
      --member "serviceAccount:$email" --role "$role" --all --quiet
    removed="$removed"$'\n'"$role"
  done <<<"$current"
  for role in $wanted; do
    key="$(_binding_key "$role")"
    if grep -qxF "$key" <<<"$current" && ! grep -qxF "$role" <<<"$removed"; then
      echo "    $key already granted"
      continue
    fi
    name="$(_condition_name "$role")"
    if [ -n "$name" ]; then
      var="CONDITION_$(_upper "$name")"
      file="$WORK_DIR/condition-$name.json"
      printf '%s\n' "${!var}" > "$file"
      _run gcloud projects add-iam-policy-binding "$PROJECT_ID" \
        --member "serviceAccount:$email" --role "$role" --condition-from-file "$file" --quiet
    else
      _run gcloud projects add-iam-policy-binding "$PROJECT_ID" \
        --member "serviceAccount:$email" --role "$role" --condition=None --quiet
    fi
  done
}

_sha256() {
  if command -v sha256sum >/dev/null 2>&1; then
    printf '%s' "$1" | sha256sum | cut -d' ' -f1
  else
    printf '%s' "$1" | shasum -a 256 | cut -d' ' -f1
  fi
}

# Pools and providers are soft-deleted for 30 days: a deleted one is restored, not recreated
# (a create with the same id fails until it is purged).
_wif_state() {
  "$@" --format='value(state)' 2>/dev/null || echo MISSING
}

_ensure_pool() {
  local state
  state="$(_wif_state gcloud iam workload-identity-pools describe "$WIF_POOL_ID" --project "$PROJECT_ID" --location global)"
  case "$state" in
    ACTIVE) echo "    exists" ;;
    DELETED) _run gcloud iam workload-identity-pools undelete "$WIF_POOL_ID" --project "$PROJECT_ID" --location global --quiet ;;
    *) _run gcloud iam workload-identity-pools create "$WIF_POOL_ID" --project "$PROJECT_ID" --location global \
         --display-name "$WIF_POOL_DISPLAY_NAME" --description "Launchpad keyless access. Created by create_gcp_service_account.sh." --quiet ;;
  esac
}

# Created or converged on every run: issuer, audience, mapping and the exact-subject condition.
_ensure_provider() {
  local state verb flags
  state="$(_wif_state gcloud iam workload-identity-pools providers describe "$PROVIDER_ID" --project "$PROJECT_ID" \
    --location global --workload-identity-pool "$WIF_POOL_ID")"
  if [ "$state" = "DELETED" ]; then
    _run gcloud iam workload-identity-pools providers undelete "$PROVIDER_ID" --project "$PROJECT_ID" \
      --location global --workload-identity-pool "$WIF_POOL_ID" --quiet
  fi
  verb=update-oidc
  [ "$state" = "MISSING" ] && verb=create-oidc
  flags=(--project "$PROJECT_ID" --location global --workload-identity-pool "$WIF_POOL_ID"
    --issuer-uri "$OIDC_ISSUER" --allowed-audiences "//iam.googleapis.com/${PROVIDER_NAME}"
    --attribute-mapping "$WIF_ATTRIBUTE_MAPPING" --attribute-condition "assertion.sub == '${SUBJECT}'"
    --display-name "Launchpad infrastructure" --description "Launchpad infrastructure ${LAUNCHPAD_INFRA_ID}" --quiet)
  _run gcloud iam workload-identity-pools providers "$verb" "$PROVIDER_ID" "${flags[@]}"
}

_ensure_state_bucket() {
  local role
  _ensure_bucket "$STATE_BUCKET"
  _run gcloud storage buckets update "gs://$STATE_BUCKET" --versioning --quiet
  for role in $STATE_BUCKET_ROLES; do
    _run gcloud storage buckets add-iam-policy-binding "gs://$STATE_BUCKET" \
      --member "serviceAccount:$DEPLOYER_EMAIL" --role "$role" --quiet
  done
}

_ensure_bucket() {
  local bucket="$1" out owner
  if out="$(gcloud storage buckets describe "gs://$bucket" --format='value(name)' 2>&1)"; then
    # Bucket names are global and these are derived from the project id, so anyone could create one
    # first in their own project and receive this project's Terraform state or source code. Use it
    # only if it is ours.
    owner="$(gcloud storage buckets describe "gs://$bucket" --raw --format='value(projectNumber)' 2>/dev/null || true)"
    [ "$owner" = "$PROJECT_NUMBER" ] \
      || _fail "The bucket $bucket exists but does not belong to project $PROJECT_ID. Launchpad will not use it. Tell Launchpad support."
    echo "    exists (in this project)"
    return 0
  fi
  case "$out" in
    *403*|*"does not have"*|*AccessDenied*)
      _fail "The bucket name $bucket is taken by another project. Tell Launchpad support; nothing else is wrong." ;;
  esac
  _run gcloud storage buckets create "gs://$bucket" --project "$PROJECT_ID" --location "$REGION" \
    --uniform-bucket-level-access --public-access-prevention --quiet
}

_ensure_build_bucket() {
  local role lifecycle="$WORK_DIR/build-bucket-lifecycle.json"
  _ensure_bucket "$BUILD_BUCKET"
  printf '{"rule":[{"action":{"type":"Delete"},"condition":{"age":%s}}]}\n' "$BUILD_BUCKET_LIFECYCLE_DAYS" > "$lifecycle"
  _run gcloud storage buckets update "gs://$BUILD_BUCKET" --lifecycle-file "$lifecycle" --quiet
  for role in $DEPLOYER_BUILD_BUCKET_ROLES; do
    _run gcloud storage buckets add-iam-policy-binding "gs://$BUILD_BUCKET" \
      --member "serviceAccount:$DEPLOYER_EMAIL" --role "$role" --quiet
  done
  for role in $BUILDER_BUILD_BUCKET_ROLES; do
    _run gcloud storage buckets add-iam-policy-binding "gs://$BUILD_BUCKET" \
      --member "serviceAccount:$BUILDER_EMAIL" --role "$role" --quiet
  done
}

PF_FAILS=0
PF_WARNS=0
_pf() {
  local level="$1"
  shift
  [ "$level" = FAIL ] && [ "$PF_STRICT" != 1 ] && level=WARN
  case "$level" in
    FAIL) PF_FAILS=$((PF_FAILS + 1)) ;;
    WARN) PF_WARNS=$((PF_WARNS + 1)) ;;
  esac
  printf '  [%s] %s\n' "$level" "$1"
  shift
  while [ $# -gt 0 ]; do printf '         %s\n' "$1"; shift; done
}

# The effective organization policy for one constraint, as gcloud's YAML; empty when unreadable.
_pf_org_policy() {
  gcloud resource-manager org-policies describe "$1" --project "$PROJECT_ID" --effective 2>/dev/null || true
}

_preflight_gcp() {
  local billing policy enabled missing api
  # A first onboarding (or a manual run) stops on FAIL; a refresh of a working project only warns.
  PF_STRICT=0
  { [ -n "${LAUNCHPAD_ONBOARDING_TOKEN:-}" ] || [ "$CALLBACK_CONFIGURED" != 1 ]; } && PF_STRICT=1
  echo ""
  echo "Project preflight v${PREFLIGHT_VERSION}, region ${REGION} (read-only; a read you may not make is skipped)"

  billing="$(gcloud billing projects describe "$PROJECT_ID" --format='value(billingEnabled)' 2>/dev/null || true)"
  case "$billing" in
    True|true) _pf PASS "Billing is enabled" ;;
    False|false) _pf FAIL "Billing is not enabled on $PROJECT_ID" "Link a billing account: https://console.cloud.google.com/billing/linkedaccount?project=$PROJECT_ID" ;;
    *) _pf SKIP "Billing: not readable (needs billing.resourceAssociations.list); check it if provisioning fails" ;;
  esac

  if [ "$KEYLESS" = "1" ]; then
    policy="$(_pf_org_policy constraints/iam.workloadIdentityPoolProviders)"
    if [ -z "$policy" ]; then
      _pf SKIP "Organization policy iam.workloadIdentityPoolProviders: not readable"
    elif grep -q "allValues: DENY" <<<"$policy" || { grep -q "deniedValues" <<<"$policy" && grep -qF "$OIDC_ISSUER" <<<"$policy"; }; then
      _pf FAIL "Your organization policy iam.workloadIdentityPoolProviders blocks Launchpad's issuer" \
        "Ask an organization admin to allow $OIDC_ISSUER in constraints/iam.workloadIdentityPoolProviders."
    elif grep -q "allowedValues" <<<"$policy" && ! grep -qF "$OIDC_ISSUER" <<<"$policy"; then
      _pf FAIL "Your organization policy iam.workloadIdentityPoolProviders allows only listed issuers, not Launchpad's" \
        "Ask an organization admin to add $OIDC_ISSUER to constraints/iam.workloadIdentityPoolProviders."
    else
      _pf PASS "Organization policy allows a workload identity provider for $OIDC_ISSUER"
    fi
  fi

  policy="$(_pf_org_policy constraints/gcp.resourceLocations)"
  if [ -z "$policy" ]; then
    _pf SKIP "Organization policy gcp.resourceLocations: not readable"
  elif ! grep -q "allowedValues\|deniedValues\|allValues: DENY" <<<"$policy"; then
    _pf PASS "Organization policy allows resources in any location"
  elif grep -qE "(^|[^a-z0-9-])${REGION}([^a-z0-9-]|$)" <<<"$policy" && ! grep -q "deniedValues" <<<"$policy"; then
    _pf PASS "Organization policy allows $REGION"
  elif grep -q "in:" <<<"$policy"; then
    _pf WARN "Organization policy gcp.resourceLocations restricts locations through value groups; $REGION may be blocked" \
      "If provisioning fails with a location constraint, pick a region your organization allows."
  else
    _pf FAIL "Organization policy gcp.resourceLocations does not allow $REGION" \
      "Create the infrastructure in a region your organization allows, or ask an organization admin."
  fi

  enabled="$(gcloud services list --enabled --project "$PROJECT_ID" --format='value(config.name)' 2>/dev/null || true)"
  if [ -z "$enabled" ]; then
    _pf SKIP "Enabled APIs: not readable"
  else
    missing=""
    for api in $REQUIRED_APIS; do grep -qxF "$api" <<<"$enabled" || missing="$missing $api"; done
    if [ -n "$missing" ]; then
      _pf INFO "This run enables:${missing}"
    else
      _pf PASS "Every API Launchpad needs is enabled"
    fi
  fi

  case "$COMPUTE_TYPE" in
    gke_autopilot) _pf INFO "While it runs, GKE Autopilot bills a cluster fee plus the pods' CPU and memory; the load balancer and any Cloud SQL database bill too." ;;
    cloud_run) _pf INFO "While it runs, Cloud Run bills per request and instance time; the VPC connector and any Cloud SQL database bill continuously." ;;
    *) _pf INFO "While it runs, the VM, its disk and static IP bill continuously." ;;
  esac

  echo "Preflight v${PREFLIGHT_VERSION}: ${PF_FAILS} failed, ${PF_WARNS} warning(s)."
  if [ "$PF_FAILS" -gt 0 ]; then
    echo "" >&2
    echo "ERROR: preflight found ${PF_FAILS} problem(s) that would make provisioning fail (see FAIL above)." >&2
    echo "       Nothing was changed in your project. Fix them and re-run the same command." >&2
    echo "       To continue anyway: export LAUNCHPAD_SKIP_PREFLIGHT=1 and re-run." >&2
    exit 1
  fi
  echo ""
}

_undo() {
  local others id role
  echo "Launchpad: remove access to Google Cloud project $PROJECT_ID"
  [ "$DRY_RUN" = "1" ] && echo "  Mode: DRY RUN (no changes)"
  if [ -n "$PROVIDER_ID" ]; then
    _step "Provider $PROVIDER_ID and its impersonation binding"
    if [ "$(_wif_state gcloud iam workload-identity-pools providers describe "$PROVIDER_ID" --project "$PROJECT_ID" \
        --location global --workload-identity-pool "$WIF_POOL_ID")" = ACTIVE ]; then
      _run gcloud iam workload-identity-pools providers delete "$PROVIDER_ID" --project "$PROJECT_ID" \
        --location global --workload-identity-pool "$WIF_POOL_ID" --quiet
    else
      echo "    already gone"
    fi
    if grep -qxF "$PRINCIPAL" <<<"$(gcloud iam service-accounts get-iam-policy "$DEPLOYER_EMAIL" --project "$PROJECT_ID" \
        --flatten='bindings[].members' --format='value(bindings.members)' 2>/dev/null || true)"; then
      _run gcloud iam service-accounts remove-iam-policy-binding "$DEPLOYER_EMAIL" --project "$PROJECT_ID" \
        --member "$PRINCIPAL" --role roles/iam.workloadIdentityUser --quiet
    fi
  fi
  others=""
  if [ "$UNDO_ALL" != 1 ]; then
    local listing
    # Shared objects go only when the pool is known to have no other provider: a listing that fails
    # (API off, missing permission, a transient error) must not look like an empty pool.
    if ! listing="$(gcloud iam workload-identity-pools providers list --project "$PROJECT_ID" --location global \
        --workload-identity-pool "$WIF_POOL_ID" --format='value(name.basename())' 2>&1)"; then
      case "$listing" in
        *NOT_FOUND*|*"not found"*) listing="" ;;
        *)
          echo ""
          echo "Could not list the pool's other providers, so the pool, service accounts and custom role were kept."
          echo "Run with --undo --all to remove them once no other Launchpad infrastructure uses this project."
          return 0 ;;
      esac
    fi
    for id in $listing; do
      [ "$id" = "$PROVIDER_ID" ] || others="$others $id"
    done
  fi
  if [ -n "$others" ]; then
    echo ""
    echo "Other Launchpad infrastructures still use this project (providers:$others)."
    echo "Kept: the pool, both service accounts and the custom role. Run with --undo --all to remove them too."
    return 0
  fi
  _step "Pool $WIF_POOL_ID, service accounts and custom roles"
  if [ "$(_wif_state gcloud iam workload-identity-pools describe "$WIF_POOL_ID" --project "$PROJECT_ID" --location global)" = ACTIVE ]; then
    _run gcloud iam workload-identity-pools delete "$WIF_POOL_ID" --project "$PROJECT_ID" --location global --quiet
  fi
  for id in "$DEPLOYER_EMAIL" "$RUNTIME_EMAIL" "$BUILDER_EMAIL"; do
    if gcloud iam service-accounts describe "$id" --project "$PROJECT_ID" >/dev/null 2>&1; then
      _run gcloud iam service-accounts delete "$id" --project "$PROJECT_ID" --quiet
    fi
  done
  for role in $CUSTOM_ROLES; do
    if gcloud iam roles describe "$role" --project "$PROJECT_ID" >/dev/null 2>&1; then
      _run gcloud iam roles delete "$role" --project "$PROJECT_ID" --quiet
    fi
  done
  echo ""
  echo "Launchpad has no access to $PROJECT_ID any more. Deleted pools, providers and service accounts stay"
  echo "recoverable for about 30 days; running the setup command again restores them."
  echo "Kept: the Terraform state bucket gs://$STATE_BUCKET and the build source bucket gs://$BUILD_BUCKET."
  echo "Once nothing Launchpad created is left, delete them with:"
  echo "  gcloud storage rm --recursive gs://$STATE_BUCKET gs://$BUILD_BUCKET"
}

_print_done() {
  echo ""
  echo "Done. Project $PROJECT_ID is set up for Launchpad (policy v$POLICY_VERSION)."
  if [ "$KEYLESS" = "1" ]; then
    echo "  Keyless: Launchpad signs 5-minute tokens for $SUBJECT; provider $PROVIDER_ID exchanges them. No key exists."
  fi
  echo "To undo later: run this script again with --undo (see --help)."
  echo ""
}

_json_escape() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
}

_post_callback() {
  local resp payload code body mock_json=false kind
  [ "$MOCK_MODE" = "1" ] && mock_json=true
  payload="$WORK_DIR/payload.json"
  resp="$WORK_DIR/response"
  if [ -n "${LAUNCHPAD_ONBOARDING_TOKEN:-}" ]; then
    kind="onboarding"
    local keyless_json=""
    if [ "$KEYLESS" = "1" ]; then
      keyless_json="$(printf ',"trust_mode":"web_identity","workload_identity_provider":"%s","state_bucket":"%s"' \
        "$(_json_escape "$PROVIDER_NAME")" "$(_json_escape "$STATE_BUCKET")")"
    fi
    printf '{"infra_id":"%s","onboarding_token":"%s","provider":"gcp","account_id":"%s","identity":{"project_id":"%s","project_number":"%s","service_account_email":"%s"%s},"policy_version":%s,"mock":%s}' \
      "$(_json_escape "$LAUNCHPAD_INFRA_ID")" "$(_json_escape "$LAUNCHPAD_ONBOARDING_TOKEN")" \
      "$(_json_escape "$PROJECT_ID")" "$(_json_escape "$PROJECT_ID")" "$(_json_escape "$PROJECT_NUMBER")" \
      "$(_json_escape "$DEPLOYER_EMAIL")" "$keyless_json" "$POLICY_VERSION" "$mock_json" > "$payload"
    echo "Reporting the connection to Launchpad..."
    code="$(curl -sS -o "$resp" -w '%{http_code}' --connect-timeout 5 --max-time 30 -X POST "$LAUNCHPAD_CALLBACK_URL" \
      -H 'Content-Type: application/json' -d @"$payload" || true)"
  else
    kind="policy-refresh"
    printf '{"infra_id":"%s","provider":"gcp","account_id":"%s","caller_arn":"%s","script":"create_gcp_service_account.sh","trust_mode":"%s","project_number":"%s","policy_version":%s,"mock":%s}' \
      "$(_json_escape "$LAUNCHPAD_INFRA_ID")" "$(_json_escape "$PROJECT_ID")" \
      "$(_json_escape "${ACTIVE_ACCOUNT:-mock}")" "$([ "$KEYLESS" = 1 ] && echo web_identity || echo none)" \
      "$(_json_escape "$PROJECT_NUMBER")" "$POLICY_VERSION" "$mock_json" > "$payload"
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
        *federation_pending*)
          echo "       A new workload identity provider can take a minute or two to work. Wait, then run the same command again." >&2 ;;
        *expired*|*"already used"*|*"Invalid onboarding token"*)
          echo "       Open the infrastructure in the dashboard, click Show setup command, and run the new command." >&2 ;;
      esac
      ;;
  esac
}

main "$@"
