#!/bin/bash
set -euo pipefail

########################################
# USAGE
########################################

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  cat <<'USAGE'
Usage: create_azure_service_principal.sh [--dry-run] [--mock]

Connects one Azure resource group to Launchpad. Run it in Azure Cloud Shell (or anywhere `az`
is signed in) as someone who can create app registrations and assign roles on the resource
group (Owner, or Contributor + User Access Administrator, on the subscription or the group).

Safe to run repeatedly. Every run converges to the current Launchpad policy:
  - creates the resource group if it does not exist
  - registers the Azure resource providers Launchpad needs
  - records the compute types the group serves (tag launchpad-compute-types) so the role
    holds the actions of all of them, not only this run's
  - creates or updates the custom role "Launchpad Deployer ..." whose only assignable scope
    is that resource group (it cannot assign roles, read Key Vault, or touch anything else)
  - creates the app registration + service principal "launchpad-<resource group>"
  - assigns the custom role to it on that resource group only
  - on the first connection, creates one client secret and sends it straight to Launchpad
    over HTTPS. The secret is never printed or written outside a private temporary file
    that is deleted at exit.

Keyless mode (LAUNCHPAD_AZURE_TRUST_MODE=web_identity, set by the dashboard when Launchpad runs its
own OIDC issuer): the same app registration and role, but no client secret. Instead the app gets a
federated identity credential that trusts Launchpad's issuer (LAUNCHPAD_OIDC_ISSUER) for exactly one
subject, infra:<infrastructure id>, and audience api://AzureADTokenExchange. Launchpad signs a
5-minute token for that subject whenever it needs access; nothing is stored. Re-running it with a
script API key on an infrastructure that uses a client secret switches it to keyless and, once
Launchpad confirms, deletes the old Launchpad secret.

Consent mode (LAUNCHPAD_AZURE_TRUST_MODE=consent, set by the dashboard when Launchpad runs its
own Azure app): no app registration and no secret are created in your tenant. Instead the
script makes sure Launchpad's app has a service principal here (admin consent normally made
it already), and assigns the same custom role to it on the resource group. Launchpad signs in
with its own certificate. Re-running it with a script API key on an infrastructure that still
uses a client secret switches that infrastructure to Launchpad's app. It also tags the resource
group "launchpad-infra-<infrastructure id>": Launchpad's app is shared by every customer and its
role cannot write tags, so Launchpad only works in a resource group that carries the tag for that
infrastructure.

Options:
  --dry-run   Show every change without making it. No secret, no callback.
  --mock      Demo mode: no az calls at all; reports a simulated connection. Only a demo
              Launchpad accepts it; production refuses mock runs.

Environment variables (the dashboard's command sets these for you):
  LAUNCHPAD_INFRA_ID                  Infrastructure id. Required for the callback.
  LAUNCHPAD_CALLBACK_URL              Launchpad callback URL. Required for the callback.
  LAUNCHPAD_ONBOARDING_TOKEN          Single-use token for the first connection.
  LAUNCHPAD_API_KEY                   Script API key, for a policy refresh (no new secret).
  LAUNCHPAD_COMPUTE_TYPE              "container_apps" (default), "aks" or "azure_vm".
  LAUNCHPAD_REGION                    Azure region for the resource group (default: eastus).
  LAUNCHPAD_RESOURCE_GROUP            Resource group (default: launchpad-<last part of the infrastructure id>).
  LAUNCHPAD_AZURE_SUBSCRIPTION_ID     Subscription the infrastructure was created for (the dashboard sets
                                      it). The script selects it, whatever az's active one is.
  LAUNCHPAD_SUBSCRIPTION_ID           Same as LAUNCHPAD_AZURE_SUBSCRIPTION_ID. Default: the active az subscription.
  LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID  Abort before changing anything if the subscription differs.
  LAUNCHPAD_TENANT_ID                 Tenant to report in mock mode only.
  LAUNCHPAD_AZURE_TRUST_MODE          "client_secret" (default), "web_identity" or "consent".
  LAUNCHPAD_OIDC_ISSUER               Launchpad's OIDC issuer (keyless mode; the dashboard sets it).
  LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID  Launchpad's app id (consent mode; the dashboard sets it).
  LAUNCHPAD_DRY_RUN=1                 Same as --dry-run.
  LAUNCHPAD_MOCK=1                    Same as --mock.

To undo (removes Launchpad's access; the resource group and what is in it stay):
  az ad app delete --id <client id printed at the end>
  az role definition delete --name "Launchpad Deployer <resource group> <subscription prefix>" \
    --scope /subscriptions/<subscription id>/resourceGroups/<resource group>
  Deleting the app registration deletes its service principal, its secret or federated
  credential, and its role assignment.
In consent mode, delete the role assignment instead of an app registration:
  az role assignment delete --assignee <Launchpad app id> --role "Launchpad Deployer ..." --scope <scope>
  az ad sp delete --id <Launchpad app id>   (optional; revokes the consent for the whole tenant)
  az tag update --resource-id <scope> --operation Delete --tags launchpad-infra-<infrastructure id>
USAGE
  exit 0
fi

# The whole script lives in main, called on the last line, so a download cut off mid-stream
# (`curl | bash`) fails to parse and runs nothing.
main() {

{ set +x; } 2>/dev/null
DRY_RUN="${LAUNCHPAD_DRY_RUN:-0}"
MOCK_MODE="${LAUNCHPAD_MOCK:-0}"
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --mock) MOCK_MODE=1 ;;
    *) _fail "Unknown option: $arg (try --help)" ;;
  esac
done
COMPUTE_TYPE="${LAUNCHPAD_COMPUTE_TYPE:-container_apps}"
LOCATION="${LAUNCHPAD_REGION:-eastus}"
LAUNCHPAD_SUBSCRIPTION_ID="${LAUNCHPAD_SUBSCRIPTION_ID:-${LAUNCHPAD_AZURE_SUBSCRIPTION_ID:-}}"
LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID="${LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID:-${LAUNCHPAD_AZURE_SUBSCRIPTION_ID:-}}"
DEFAULT_RESOURCE_GROUP="launchpad"
if [ -n "${LAUNCHPAD_INFRA_ID:-}" ]; then
  DEFAULT_RESOURCE_GROUP="launchpad-${LAUNCHPAD_INFRA_ID##*-}"
fi
RESOURCE_GROUP="${LAUNCHPAD_RESOURCE_GROUP:-$DEFAULT_RESOURCE_GROUP}"
TRUST_MODE="${LAUNCHPAD_AZURE_TRUST_MODE:-client_secret}"
PLATFORM_CLIENT_ID="${LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID:-}"
OIDC_ISSUER="${LAUNCHPAD_OIDC_ISSUER:-}"
case "$TRUST_MODE" in
  client_secret) ;;
  web_identity)
    [[ "${LAUNCHPAD_INFRA_ID:-}" =~ ^[0-9a-fA-F-]{36}$ ]] \
      || _fail "Keyless mode needs LAUNCHPAD_INFRA_ID (the infrastructure id, a UUID). Copy the full command from the dashboard again."
    [[ "$OIDC_ISSUER" =~ ^https://[a-z0-9.-]+$ ]] \
      || _fail "Keyless mode needs LAUNCHPAD_OIDC_ISSUER (https://<Launchpad host>, no path). Copy the full command from the dashboard again." ;;
  consent)
    [ -z "${LAUNCHPAD_INFRA_ID:-}" ] || [[ "$LAUNCHPAD_INFRA_ID" =~ ^[0-9a-fA-F-]{36}$ ]] \
      || _fail "LAUNCHPAD_INFRA_ID must be the infrastructure id (a UUID). Copy the full command from the dashboard again."
    [[ "$PLATFORM_CLIENT_ID" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]] \
      || _fail "Consent mode needs LAUNCHPAD_AZURE_PLATFORM_CLIENT_ID (Launchpad's app id). Copy the full command from the dashboard again." ;;
  *) _fail "LAUNCHPAD_AZURE_TRUST_MODE must be client_secret, web_identity or consent (got '$TRUST_MODE')." ;;
esac
[[ "$RESOURCE_GROUP" =~ ^[-A-Za-z0-9_.()]{1,90}$ ]] && [[ "$RESOURCE_GROUP" != *. ]] \
  || _fail "LAUNCHPAD_RESOURCE_GROUP '$RESOURCE_GROUP' is not a valid resource group name."

# BEGIN GENERATED: azure-policy — source: deployment-services/infrastructure-service/api/cloud_providers/azure/policy.json
POLICY_VERSION=5
ROLE_NAME_PREFIX="Launchpad Deployer"
ROLE_DESCRIPTION="Lets Launchpad provision and deploy inside one resource group. Created by create_azure_service_principal.sh."
COMPUTE_TYPES="aks container_apps azure_vm"
FEDERATED_AUDIENCE="api://AzureADTokenExchange"
FEDERATED_SUBJECT_PREFIX="infra:"
FEDERATED_CREDENTIAL_PREFIX="launchpad-infra-"
ROLE_ASSIGNMENT_CONDITION="((!(ActionMatches{'Microsoft.Authorization/roleAssignments/write'})) OR (@Request[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {7f951dda-4ed3-4680-a7ca-43fe172d538d, 4d97b98b-1d4f-4787-a291-c67834d212e7})) AND ((!(ActionMatches{'Microsoft.Authorization/roleAssignments/delete'})) OR (@Resource[Microsoft.Authorization/roleAssignments:RoleDefinitionId] ForAnyOfAnyValues:GuidEquals {7f951dda-4ed3-4680-a7ca-43fe172d538d, 4d97b98b-1d4f-4787-a291-c67834d212e7}))"
# shellcheck disable=SC2034  # read by name, per compute type
{
RESOURCE_PROVIDERS_AKS="Microsoft.App Microsoft.Cache Microsoft.ContainerRegistry Microsoft.ContainerService Microsoft.CostManagement Microsoft.DBforMySQL Microsoft.DBforPostgreSQL Microsoft.Insights Microsoft.KeyVault Microsoft.ManagedIdentity Microsoft.Network Microsoft.OperationalInsights Microsoft.Storage"
ACTIONS_AKS="Microsoft.App/containerApps/read Microsoft.App/managedEnvironments/read Microsoft.Authorization/roleAssignments/delete Microsoft.Authorization/roleAssignments/read Microsoft.Authorization/roleAssignments/write Microsoft.Cache/redis/* Microsoft.ContainerRegistry/registries/* Microsoft.ContainerService/managedClusters/* Microsoft.ContainerService/managedClusters/agentPools/read Microsoft.ContainerService/managedClusters/read Microsoft.CostManagement/*/read Microsoft.DBforMySQL/flexibleServers/* Microsoft.DBforPostgreSQL/flexibleServers/* Microsoft.Insights/diagnosticSettings/* Microsoft.Insights/metricDefinitions/read Microsoft.Insights/metrics/read Microsoft.KeyVault/vaults/* Microsoft.ManagedIdentity/userAssignedIdentities/* Microsoft.Network/applicationGateways/read Microsoft.Network/loadBalancers/read Microsoft.Network/networkSecurityGroups/* Microsoft.Network/networkSecurityGroups/read Microsoft.Network/privateDnsZones/* Microsoft.Network/privateEndpoints/* Microsoft.Network/publicIPAddresses/* Microsoft.Network/publicIPAddresses/read Microsoft.Network/virtualNetworks/* Microsoft.Network/virtualNetworks/read Microsoft.OperationalInsights/workspaces/* Microsoft.Resources/deployments/* Microsoft.Resources/subscriptions/resourceGroups/read Microsoft.Resources/subscriptions/resourceGroups/resources/read Microsoft.Storage/storageAccounts/*"
COMPUTE_ACTIONS_AKS="Microsoft.ContainerService/managedClusters/*"
DATA_ACTIONS_AKS="Microsoft.ContainerService/managedClusters/* Microsoft.Storage/storageAccounts/blobServices/containers/blobs/*"
RESOURCE_PROVIDERS_CONTAINER_APPS="Microsoft.App Microsoft.Cache Microsoft.ContainerRegistry Microsoft.ContainerService Microsoft.CostManagement Microsoft.DBforMySQL Microsoft.DBforPostgreSQL Microsoft.Insights Microsoft.KeyVault Microsoft.ManagedIdentity Microsoft.Network Microsoft.OperationalInsights Microsoft.Storage"
ACTIONS_CONTAINER_APPS="Microsoft.App/containerApps/* Microsoft.App/containerApps/read Microsoft.App/managedEnvironments/* Microsoft.App/managedEnvironments/read Microsoft.Authorization/roleAssignments/delete Microsoft.Authorization/roleAssignments/read Microsoft.Authorization/roleAssignments/write Microsoft.Cache/redis/* Microsoft.ContainerRegistry/registries/* Microsoft.ContainerService/managedClusters/agentPools/read Microsoft.ContainerService/managedClusters/read Microsoft.CostManagement/*/read Microsoft.DBforMySQL/flexibleServers/* Microsoft.DBforPostgreSQL/flexibleServers/* Microsoft.Insights/diagnosticSettings/* Microsoft.Insights/metricDefinitions/read Microsoft.Insights/metrics/read Microsoft.KeyVault/vaults/* Microsoft.ManagedIdentity/userAssignedIdentities/* Microsoft.Network/applicationGateways/read Microsoft.Network/loadBalancers/read Microsoft.Network/networkSecurityGroups/* Microsoft.Network/networkSecurityGroups/read Microsoft.Network/privateDnsZones/* Microsoft.Network/privateEndpoints/* Microsoft.Network/publicIPAddresses/* Microsoft.Network/publicIPAddresses/read Microsoft.Network/virtualNetworks/* Microsoft.Network/virtualNetworks/read Microsoft.OperationalInsights/workspaces/* Microsoft.Resources/deployments/* Microsoft.Resources/subscriptions/resourceGroups/read Microsoft.Resources/subscriptions/resourceGroups/resources/read Microsoft.Storage/storageAccounts/*"
COMPUTE_ACTIONS_CONTAINER_APPS="Microsoft.App/containerApps/* Microsoft.App/managedEnvironments/*"
DATA_ACTIONS_CONTAINER_APPS="Microsoft.Storage/storageAccounts/blobServices/containers/blobs/*"
RESOURCE_PROVIDERS_AZURE_VM="Microsoft.App Microsoft.Cache Microsoft.Compute Microsoft.ContainerRegistry Microsoft.ContainerService Microsoft.CostManagement Microsoft.DBforMySQL Microsoft.DBforPostgreSQL Microsoft.Insights Microsoft.KeyVault Microsoft.ManagedIdentity Microsoft.Network Microsoft.OperationalInsights Microsoft.Storage"
ACTIONS_AZURE_VM="Microsoft.App/containerApps/read Microsoft.App/managedEnvironments/read Microsoft.Authorization/roleAssignments/delete Microsoft.Authorization/roleAssignments/read Microsoft.Authorization/roleAssignments/write Microsoft.Cache/redis/* Microsoft.Compute/disks/* Microsoft.Compute/virtualMachines/* Microsoft.ContainerRegistry/registries/* Microsoft.ContainerService/managedClusters/agentPools/read Microsoft.ContainerService/managedClusters/read Microsoft.CostManagement/*/read Microsoft.DBforMySQL/flexibleServers/* Microsoft.DBforPostgreSQL/flexibleServers/* Microsoft.Insights/diagnosticSettings/* Microsoft.Insights/metricDefinitions/read Microsoft.Insights/metrics/read Microsoft.KeyVault/vaults/* Microsoft.ManagedIdentity/userAssignedIdentities/* Microsoft.Network/applicationGateways/read Microsoft.Network/loadBalancers/read Microsoft.Network/networkInterfaces/* Microsoft.Network/networkSecurityGroups/* Microsoft.Network/networkSecurityGroups/read Microsoft.Network/privateDnsZones/* Microsoft.Network/privateEndpoints/* Microsoft.Network/publicIPAddresses/* Microsoft.Network/publicIPAddresses/read Microsoft.Network/virtualNetworks/* Microsoft.Network/virtualNetworks/read Microsoft.OperationalInsights/workspaces/* Microsoft.Resources/deployments/* Microsoft.Resources/subscriptions/resourceGroups/read Microsoft.Resources/subscriptions/resourceGroups/resources/read Microsoft.Storage/storageAccounts/*"
COMPUTE_ACTIONS_AZURE_VM="Microsoft.Compute/disks/* Microsoft.Compute/virtualMachines/* Microsoft.Network/networkInterfaces/*"
DATA_ACTIONS_AZURE_VM="Microsoft.Storage/storageAccounts/blobServices/containers/blobs/*"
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
  SUBSCRIPTION_ID="${LAUNCHPAD_SUBSCRIPTION_ID:-}"
  [ -n "$SUBSCRIPTION_ID" ] || _fail "Mock mode needs LAUNCHPAD_AZURE_SUBSCRIPTION_ID (the subscription the infrastructure was created with)."
  TENANT_ID="${LAUNCHPAD_TENANT_ID:-00000000-0000-0000-0000-000000000000}"
  CALLER="mock"
else
  command -v az >/dev/null 2>&1 \
    || _fail "The Azure CLI (az) is not installed. Open Azure Cloud Shell (https://shell.azure.com) and run the command there."
  az account show >/dev/null 2>&1 || _fail "az is not signed in. Run: az login"
  if [ -n "${LAUNCHPAD_SUBSCRIPTION_ID:-}" ]; then
    az account set --subscription "$LAUNCHPAD_SUBSCRIPTION_ID" >/dev/null 2>&1 \
      || _fail "Cannot select subscription '$LAUNCHPAD_SUBSCRIPTION_ID'. Run: az account list -o table"
  fi
  SUBSCRIPTION_ID="$(az account show --query id -o tsv)"
  TENANT_ID="$(az account show --query tenantId -o tsv)"
  CALLER="$(az account show --query user.name -o tsv 2>/dev/null || echo unknown)"
fi

if [ -n "${LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID:-}" ] && [ "$SUBSCRIPTION_ID" != "$LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID" ]; then
  _fail "This infrastructure was created for subscription '$LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID', but the active subscription is '$SUBSCRIPTION_ID'. Nothing was changed. Run: az account set --subscription $LAUNCHPAD_EXPECTED_SUBSCRIPTION_ID"
fi

SCOPE="/subscriptions/${SUBSCRIPTION_ID}/resourceGroups/${RESOURCE_GROUP}"
ROLE_NAME="${ROLE_NAME_PREFIX} ${RESOURCE_GROUP} ${SUBSCRIPTION_ID:0:8}"
APP_NAME="launchpad-${RESOURCE_GROUP}"
SECRET_NAME="launchpad-${LAUNCHPAD_INFRA_ID:-manual}"
SECRET_NAME="${SECRET_NAME:0:40}"

echo "Launchpad: connect Azure resource group"
echo "  Subscription:     $SUBSCRIPTION_ID"
echo "  Tenant:           $TENANT_ID"
echo "  Resource group:   $RESOURCE_GROUP ($LOCATION)"
echo "  Compute:          $COMPUTE_TYPE"
echo "  Policy version:   $POLICY_VERSION"
echo "  Custom role:      $ROLE_NAME"
if [ "$TRUST_MODE" = "consent" ]; then
  echo "  Launchpad app:    $PLATFORM_CLIENT_ID (consent; no app registration or secret in your tenant)"
else
  echo "  App registration: $APP_NAME"
fi
if [ "$TRUST_MODE" = "web_identity" ]; then
  FIC_NAME="${FEDERATED_CREDENTIAL_PREFIX}${LAUNCHPAD_INFRA_ID}"
  FIC_SUBJECT="${FEDERATED_SUBJECT_PREFIX}${LAUNCHPAD_INFRA_ID}"
  echo "  Trust:            keyless (federated credential $FIC_NAME; issuer $OIDC_ISSUER, subject $FIC_SUBJECT)"
fi
[ "$MOCK_MODE" = "1" ] && echo "  Mode:             MOCK (demo; no az calls)"
[ "$DRY_RUN" = "1" ] && echo "  Mode:             DRY RUN (no changes, no secret, no callback)"
SP_OBJECT_ID=""
echo ""

WORK_DIR="$(umask 077; mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT

if [ "$MOCK_MODE" = "1" ]; then
  CLIENT_ID="$(_mock_uuid "client:${LAUNCHPAD_INFRA_ID:-manual}")"
  [ "$TRUST_MODE" = "consent" ] && CLIENT_ID="$PLATFORM_CLIENT_ID"
else
  _step "Resource group"
  if [ "$(az group exists --name "$RESOURCE_GROUP" 2>/dev/null || echo false)" = "true" ]; then
    echo "    $RESOURCE_GROUP exists"
  else
    _run az group create --name "$RESOURCE_GROUP" --location "$LOCATION" --tags app=launchpad
  fi

  # Infrastructures that share an explicit resource group share this custom role, so it holds
  # the actions of every compute type the group serves. Writing only this run's type would
  # strip the actions another infrastructure in the group still needs.
  _step "Compute types served by $RESOURCE_GROUP"
  SERVED_COMPUTE_TYPES="$(_served_compute_types)"
  echo "    ${SERVED_COMPUTE_TYPES// /, }"
  _run az tag update --resource-id "$SCOPE" --operation Merge \
    --tags "${SERVED_TYPES_TAG}=${SERVED_COMPUTE_TYPES// /+}"

  _step "Resource providers"
  for namespace in $(_lists_for RESOURCE_PROVIDERS "$SERVED_COMPUTE_TYPES"); do
    _run az provider register --namespace "$namespace"
  done

  _step "Custom role (assignable only to $SCOPE)"
  ROLE_FILE="$WORK_DIR/role.json"
  _role_definition "$(_lists_for ACTIONS "$SERVED_COMPUTE_TYPES")" "$(_lists_for DATA_ACTIONS "$SERVED_COMPUTE_TYPES")" > "$ROLE_FILE"
  if [ -n "$(az role definition list --name "$ROLE_NAME" --custom-role-only true --scope "$SCOPE" --query '[0].id' -o tsv 2>/dev/null || true)" ]; then
    _run az role definition update --role-definition "@$ROLE_FILE"
  else
    _run az role definition create --role-definition "@$ROLE_FILE"
  fi

  if [ "$TRUST_MODE" = "consent" ]; then
    _ensure_platform_service_principal
  else
    _step "App registration and service principal"
    APP_MATCHES="$(az ad app list --display-name "$APP_NAME" --query '[].appId' -o tsv 2>/dev/null || true)"
    [ "$(printf '%s\n' "$APP_MATCHES" | grep -c .)" -le 1 ] \
      || _fail "More than one app registration is named $APP_NAME. Delete the ones you did not create with this script, then re-run."
    CLIENT_ID="$APP_MATCHES"
    if [ -n "$CLIENT_ID" ]; then
      # Display names are not unique and any tenant member can register an app: only adopt one
      # the signed-in user owns, or its credential and role assignment would go to someone else.
      ME="$(az ad signed-in-user show --query id -o tsv 2>/dev/null || true)"
      [ -n "$ME" ] && [ -n "$(az ad app owner list --id "$CLIENT_ID" --query "[?id=='$ME'].id" -o tsv 2>/dev/null || true)" ] \
        || _fail "An app registration named $APP_NAME ($CLIENT_ID) already exists and you are not one of its owners. Delete it or ask its owner to add you, then re-run."
      echo "    $APP_NAME exists ($CLIENT_ID)"
    elif [ "$DRY_RUN" = "1" ]; then
      echo "    would run: az ad app create --display-name $APP_NAME"
      CLIENT_ID="<new>"
    else
      CLIENT_ID="$(_capture az ad app create --display-name "$APP_NAME" --sign-in-audience AzureADMyOrg --query appId -o tsv)"
      echo "    created $APP_NAME ($CLIENT_ID)"
    fi
    SP_OBJECT_ID="$(az ad sp show --id "$CLIENT_ID" --query id -o tsv 2>/dev/null || true)"
    if [ -z "$SP_OBJECT_ID" ]; then
      if [ "$DRY_RUN" = "1" ]; then
        echo "    would run: az ad sp create --id $CLIENT_ID"
      else
        SP_OBJECT_ID="$(_capture az ad sp create --id "$CLIENT_ID" --query id -o tsv)"
      fi
    fi
    if [ "$TRUST_MODE" = "web_identity" ]; then
      _ensure_federated_credential
    fi
  fi

  _step "Role assignment on $RESOURCE_GROUP (it may assign only AcrPull and Network Contributor)"
  if [ "$DRY_RUN" = "1" ]; then
    echo "    would run: az role assignment create --assignee-object-id <service principal> --role \"$ROLE_NAME\" --scope $SCOPE --condition <AcrPull/Network Contributor only> --condition-version 2.0"
  else
    _converge_role_assignment
  fi
  if [ "$TRUST_MODE" = "consent" ] && [ -n "${LAUNCHPAD_INFRA_ID:-}" ]; then
    _step "Tag $RESOURCE_GROUP for this infrastructure"
    _run az tag update --resource-id "$SCOPE" --operation Merge --tags "launchpad-infra-${LAUNCHPAD_INFRA_ID}=consent"
  fi
fi

if [ "$DRY_RUN" = "1" ]; then
  echo ""
  echo "Dry run finished. Nothing was changed, no secret was created, and Launchpad was not contacted."
  exit 0
fi

if [ "$CALLBACK_CONFIGURED" != "1" ]; then
  _print_done
  echo "LAUNCHPAD_INFRA_ID and LAUNCHPAD_CALLBACK_URL are not set, so no secret was created and Launchpad was not told."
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

_explain_az_error() {
  local out="$1"
  case "$out" in
    *AuthorizationFailed*|*"does not have authorization"*|*"Insufficient privileges"*)
      echo "You need Owner (or Contributor + User Access Administrator) on the subscription or resource group, and permission to create app registrations in the tenant." >&2 ;;
  esac
  echo "Everything done so far is safe to keep; fix the cause and run the same command again." >&2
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
    _explain_az_error "$out"
    exit 1
  fi
}

_capture() {
  local out
  if ! out="$("$@" 2>"$WORK_DIR/stderr")"; then
    echo "" >&2
    echo "ERROR: this command failed:" >&2
    echo "    $*" >&2
    sed 's/^/    /' "$WORK_DIR/stderr" >&2
    _explain_az_error "$(cat "$WORK_DIR/stderr")"
    exit 1
  fi
  printf '%s' "$out"
}

SERVED_TYPES_TAG="launchpad-compute-types"

_known_compute_type() {
  case " $COMPUTE_TYPES " in *" $1 "*) return 0 ;; esac
  return 1
}

_upper() {
  printf '%s' "$1" | tr '[:lower:]' '[:upper:]'
}

# Words of the named per-compute-type lists, merged over the given compute types, one per line.
# Actions hold "*", so the lists are never word-split unquoted.
_lists_for() {
  local kind="$1" type var
  for type in $2; do
    var="${kind}_$(_upper "$type")"
    printf '%s\n' "${!var}" | tr ' ' '\n'
  done | grep -v '^$' | sort -u
}

# This run's compute type, the types the resource group's tag records from earlier runs, and
# (for a role created before that tag existed) every type whose own actions the role holds.
_served_compute_types() {
  local recorded existing type var missing action served="$COMPUTE_TYPE"
  recorded="$(az group show --name "$RESOURCE_GROUP" --query "tags.\"${SERVED_TYPES_TAG}\"" -o tsv 2>/dev/null || true)"
  existing="$(az role definition list --name "$ROLE_NAME" --custom-role-only true --scope "$SCOPE" \
    --query '[0].permissions[0].actions' -o tsv 2>/dev/null | tr '\t' '\n' || true)"
  for type in $COMPUTE_TYPES; do
    case "+$recorded+" in *"+$type+"*) served="$served $type"; continue ;; esac
    var="COMPUTE_ACTIONS_$(_upper "$type")"
    missing=0
    while IFS= read -r action; do
      [ -n "$action" ] || continue
      grep -qxF "$action" <<<"$existing" || missing=1
    done < <(printf '%s\n' "${!var}" | tr ' ' '\n')
    [ -n "${!var}" ] && [ "$missing" = 0 ] && served="$served $type"
  done
  tr ' ' '\n' <<<"$served" | sort -u | tr '\n' ' ' | sed 's/ $//'
}

_role_definition() {
  local actions data_actions=""
  actions="$(printf '%s\n' "$1" | sed -e 's/.*/    "&"/' -e '$!s/$/,/')"
  [ -z "${2:-}" ] || data_actions="$(printf '%s\n' "$2" | sed -e 's/.*/    "&"/' -e '$!s/$/,/')"
  cat <<JSON
{
  "Name": "${ROLE_NAME}",
  "IsCustom": true,
  "Description": "${ROLE_DESCRIPTION}",
  "Actions": [
${actions}
  ],
  "NotActions": [],
  "DataActions": [
${data_actions}
  ],
  "NotDataActions": [],
  "AssignableScopes": [
    "${SCOPE}"
  ]
}
JSON
}

# A stable, made-up app id for mock runs, so the demo terminal never shows the infrastructure id
# where a client id belongs.
_mock_uuid() {
  local hex="" i
  for i in 1 2 3 4; do hex="$hex$(printf '%08x' "$(printf '%s' "$1.$i" | cksum | cut -d' ' -f1)")"; done
  printf '%s-%s-4%s-8%s-%s' "${hex:0:8}" "${hex:8:4}" "${hex:13:3}" "${hex:17:3}" "${hex:20:12}"
}

# Launchpad's assignment always carries ROLE_ASSIGNMENT_CONDITION, which limits the role's own
# roleAssignments write/delete to AcrPull and Network Contributor. An assignment made by an older
# script (no condition, or a different one) is replaced.
_converge_role_assignment() {
  local current id condition
  current="$(az role assignment list --assignee "$SP_OBJECT_ID" --role "$ROLE_NAME" --scope "$SCOPE" \
    --query '[0].[id, condition]' -o tsv 2>/dev/null || true)"
  id="$(printf '%s' "$current" | cut -f1)"
  condition="$(printf '%s' "$current" | cut -f2-)"
  if [ -n "$id" ] && [ "$condition" = "$ROLE_ASSIGNMENT_CONDITION" ]; then
    echo "    already assigned, with the condition"
    return 0
  fi
  if [ -n "$id" ]; then
    echo "    replacing an assignment without Launchpad's current condition"
    _run az role assignment delete --ids "$id"
  fi
  _assign_role_with_retry
}

_assign_role_with_retry() {
  local attempt out
  for attempt in 1 2 3 4 5 6; do
    if out="$(az role assignment create --assignee-object-id "$SP_OBJECT_ID" --assignee-principal-type ServicePrincipal \
        --role "$ROLE_NAME" --scope "$SCOPE" --condition "$ROLE_ASSIGNMENT_CONDITION" --condition-version 2.0 2>&1)"; then
      echo "    assigned"
      return 0
    fi
    case "$out" in
      *RoleDefinitionDoesNotExist*|*PrincipalNotFound*|*"does not exist in the directory"*)
        echo "    Azure is still propagating the new role or principal (attempt $attempt/6); waiting 10s..."
        sleep "${LAUNCHPAD_RETRY_SLEEP:-10}" ;;
      *)
        echo "" >&2
        echo "ERROR: role assignment failed:" >&2
        printf '%s\n' "$out" | sed 's/^/    /' >&2
        _explain_az_error "$out"
        exit 1 ;;
    esac
  done
  _fail "Azure did not finish propagating the role or service principal in time. Run the same command again in a minute."
}

# Consent mode: Launchpad's multi-tenant app needs a service principal in this tenant. Admin consent
# normally created it; create it only if it is missing (an unconditional create fails when it exists).
_ensure_platform_service_principal() {
  _step "Service principal for Launchpad's app ($PLATFORM_CLIENT_ID)"
  CLIENT_ID="$PLATFORM_CLIENT_ID"
  SP_OBJECT_ID="$(az ad sp show --id "$CLIENT_ID" --query id -o tsv 2>/dev/null || true)"
  if [ -n "$SP_OBJECT_ID" ]; then
    echo "    exists ($SP_OBJECT_ID)"
  elif [ "$DRY_RUN" = "1" ]; then
    echo "    would run: az ad sp create --id $CLIENT_ID"
  else
    SP_OBJECT_ID="$(_capture az ad sp create --id "$CLIENT_ID" --query id -o tsv)"
    echo "    created ($SP_OBJECT_ID)"
  fi
}

# Keyless mode: one federated identity credential per infrastructure on the app, matching exactly
# Launchpad's issuer, this infrastructure's subject and the token-exchange audience. Re-runs leave a
# matching credential alone and correct one that drifted.
_ensure_federated_credential() {
  local current params="$WORK_DIR/federated-credential.json"
  _step "Federated credential $FIC_NAME (trusts $OIDC_ISSUER for $FIC_SUBJECT only)"
  cat > "$params" <<JSON
{
  "name": "${FIC_NAME}",
  "issuer": "${OIDC_ISSUER}",
  "subject": "${FIC_SUBJECT}",
  "audiences": ["${FEDERATED_AUDIENCE}"],
  "description": "Launchpad infrastructure ${LAUNCHPAD_INFRA_ID}. Created by create_azure_service_principal.sh."
}
JSON
  if [ "$DRY_RUN" = "1" ]; then
    echo "    would run: az ad app federated-credential create --id $CLIENT_ID --parameters <issuer, subject, audience above>"
    return 0
  fi
  current="$(az ad app federated-credential list --id "$CLIENT_ID" \
    --query "[?name=='${FIC_NAME}'] | [0].[issuer, subject, join(',', audiences)]" -o tsv 2>/dev/null || true)"
  if [ -z "$current" ]; then
    _run az ad app federated-credential create --id "$CLIENT_ID" --parameters "@$params"
    echo "    created"
  elif [ "$current" = "$(printf '%s\t%s\t%s' "$OIDC_ISSUER" "$FIC_SUBJECT" "$FEDERATED_AUDIENCE")" ]; then
    echo "    already in place"
  else
    _run az ad app federated-credential update --id "$CLIENT_ID" --federated-credential-id "$FIC_NAME" --parameters "@$params"
    echo "    corrected (it did not match Launchpad's issuer, subject or audience)"
  fi
}

# After Launchpad accepted a keyless connection, the client secret an earlier run sent it is unused.
_delete_launchpad_secrets() {
  local old
  [ "$MOCK_MODE" = "1" ] && return 0
  for old in $(az ad app credential list --id "$CLIENT_ID" --query "[?displayName=='${SECRET_NAME}'].keyId" -o tsv 2>/dev/null || true); do
    az ad app credential delete --id "$CLIENT_ID" --key-id "$old" >/dev/null 2>&1 \
      && echo "Deleted the client secret Launchpad no longer uses ($old)."
  done
  return 0
}

_print_done() {
  echo ""
  echo "Done. Resource group $RESOURCE_GROUP is set up for Launchpad (policy v$POLICY_VERSION)."
  if [ "$TRUST_MODE" = "web_identity" ]; then
    echo "  Client id: $CLIENT_ID (keyless: Launchpad signs short-lived tokens for $FIC_SUBJECT; no secret exists)"
    echo "To undo later: az ad app delete --id $CLIENT_ID   (see --help for the role definition)"
  elif [ "$TRUST_MODE" = "consent" ]; then
    echo "  Launchpad app: $CLIENT_ID (signs in with Launchpad's certificate; no secret was created)"
    echo "To undo later: az role assignment delete --assignee $CLIENT_ID --role \"$ROLE_NAME\" --scope $SCOPE"
    _note_previous_app_registration
  else
    echo "  Client id: $CLIENT_ID"
    echo "To undo later: az ad app delete --id $CLIENT_ID   (see --help for the role definition)"
  fi
  echo ""
}

# After switching an existing connection to Launchpad's app, the old per-customer app registration
# (and its secret) is no longer used. Point at it; never delete it on the customer's behalf.
_note_previous_app_registration() {
  local old
  [ "$MOCK_MODE" = "1" ] && return 0
  old="$(az ad app list --display-name "$APP_NAME" --query '[].appId' -o tsv 2>/dev/null || true)"
  [ -n "$old" ] || return 0
  echo "  The app registration $APP_NAME ($old) is no longer used by Launchpad once it confirms the switch."
  echo "  Delete it, with its secret: az ad app delete --id $old"
}

_json_escape() {
  printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
}

# Writes a fresh client secret into the payload file. The secret goes from az's stdout straight
# into a 0600 file in a 0700 directory; it is never echoed, never on a command line, and the
# directory is removed at exit. Older Launchpad secrets for this infrastructure are revoked.
_write_onboarding_payload() {
  local payload="$1" secret_file="$WORK_DIR/secret" mock_json="$2" old
  if [ "$TRUST_MODE" = "consent" ] || [ "$TRUST_MODE" = "web_identity" ]; then
    printf '{"infra_id":"%s","onboarding_token":"%s","provider":"azure","account_id":"%s","identity":{"tenant_id":"%s","subscription_id":"%s","client_id":"%s","resource_group":"%s","trust_mode":"'"$TRUST_MODE"'","service_principal_id":"%s"},"policy_version":%s,"mock":%s}' \
      "$(_json_escape "$LAUNCHPAD_INFRA_ID")" "$(_json_escape "$LAUNCHPAD_ONBOARDING_TOKEN")" "$(_json_escape "$SUBSCRIPTION_ID")" \
      "$(_json_escape "$TENANT_ID")" "$(_json_escape "$SUBSCRIPTION_ID")" "$(_json_escape "$CLIENT_ID")" \
      "$(_json_escape "$RESOURCE_GROUP")" "$(_json_escape "$SP_OBJECT_ID")" "$POLICY_VERSION" "$mock_json" > "$payload"
    return 0
  fi
  if [ "$MOCK_MODE" = "1" ]; then
    printf '{"infra_id":"%s","onboarding_token":"%s","provider":"azure","account_id":"%s","identity":{"tenant_id":"%s","subscription_id":"%s","client_id":"%s","resource_group":"%s"},"policy_version":%s,"mock":%s}' \
      "$(_json_escape "$LAUNCHPAD_INFRA_ID")" "$(_json_escape "$LAUNCHPAD_ONBOARDING_TOKEN")" "$(_json_escape "$SUBSCRIPTION_ID")" \
      "$(_json_escape "$TENANT_ID")" "$(_json_escape "$SUBSCRIPTION_ID")" "$(_json_escape "$CLIENT_ID")" \
      "$(_json_escape "$RESOURCE_GROUP")" "$POLICY_VERSION" "$mock_json" > "$payload"
    return 0
  fi
  for old in $(az ad app credential list --id "$CLIENT_ID" --query "[?displayName=='${SECRET_NAME}'].keyId" -o tsv 2>/dev/null || true); do
    az ad app credential delete --id "$CLIENT_ID" --key-id "$old" >/dev/null 2>&1 || true
  done
  if ! az ad app credential reset --id "$CLIENT_ID" --append --display-name "$SECRET_NAME" --years 1 \
      --query password -o tsv > "$secret_file" 2>"$WORK_DIR/stderr"; then
    echo "" >&2
    echo "ERROR: could not create the client secret:" >&2
    sed 's/^/    /' "$WORK_DIR/stderr" >&2
    _explain_az_error "$(cat "$WORK_DIR/stderr")"
    exit 1
  fi
  {
    printf '{"infra_id":"%s","onboarding_token":"%s","provider":"azure","account_id":"%s","identity":{"tenant_id":"%s","subscription_id":"%s","client_id":"%s","resource_group":"%s"},"credentials":{"client_secret":"' \
      "$(_json_escape "$LAUNCHPAD_INFRA_ID")" "$(_json_escape "$LAUNCHPAD_ONBOARDING_TOKEN")" "$(_json_escape "$SUBSCRIPTION_ID")" \
      "$(_json_escape "$TENANT_ID")" "$(_json_escape "$SUBSCRIPTION_ID")" "$(_json_escape "$CLIENT_ID")" "$(_json_escape "$RESOURCE_GROUP")"
    tr -d '\n' < "$secret_file" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'
    printf '"},"policy_version":%s,"mock":%s}' "$POLICY_VERSION" "$mock_json"
  } > "$payload"
  rm -f "$secret_file"
}

_post_callback() {
  local resp="$WORK_DIR/response" payload="$WORK_DIR/payload.json" code body mock_json=false kind
  [ "$MOCK_MODE" = "1" ] && mock_json=true
  if [ -n "${LAUNCHPAD_ONBOARDING_TOKEN:-}" ]; then
    kind="onboarding"
    _write_onboarding_payload "$payload" "$mock_json"
    echo "Reporting the connection to Launchpad..."
    code="$(curl -sS -o "$resp" -w '%{http_code}' --connect-timeout 5 --max-time 30 -X POST "$LAUNCHPAD_CALLBACK_URL" \
      -H 'Content-Type: application/json' -d @"$payload" || true)"
  else
    kind="policy-refresh"
    printf '{"infra_id":"%s","provider":"azure","account_id":"%s","tenant_id":"%s","client_id":"%s","trust_mode":"%s","caller_arn":"%s","script":"create_azure_service_principal.sh","policy_version":%s,"mock":%s}' \
      "$(_json_escape "$LAUNCHPAD_INFRA_ID")" "$(_json_escape "$SUBSCRIPTION_ID")" "$(_json_escape "$TENANT_ID")" \
      "$(_json_escape "${CLIENT_ID:-}")" "$TRUST_MODE" "$(_json_escape "$CALLER")" "$POLICY_VERSION" "$mock_json" > "$payload"
    headers="$WORK_DIR/headers"
    (umask 077; printf 'X-API-Key: %s\n' "$LAUNCHPAD_API_KEY" > "$headers")
    echo "Reporting the policy refresh to Launchpad..."
    code="$(curl -sS -o "$resp" -w '%{http_code}' --connect-timeout 5 --max-time 15 -X POST "$LAUNCHPAD_CALLBACK_URL" \
      -H 'Content-Type: application/json' -H @"$headers" -d @"$payload" || true)"
  fi
  rm -f "$payload"
  code="${code:-000}"
  body="$(cat "$resp" 2>/dev/null || true)"
  echo "Callback HTTP status: $code"
  case "$code" in
    200|201|202)
      # Only once Launchpad says it now signs in keylessly: a refresh that changed nothing still answers 2xx.
      if [ "$TRUST_MODE" = "web_identity" ] && { [ "$kind" = "onboarding" ] || grep -q '"trust_mode"[[:space:]]*:[[:space:]]*"web_identity"' <<<"$body"; }; then
        _delete_launchpad_secrets
      fi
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
  if [ "$MOCK_MODE" != "1" ] && [ "$kind" = "onboarding" ]; then
    if [ "$TRUST_MODE" = "consent" ] || [ "$TRUST_MODE" = "web_identity" ]; then
      echo "       The role assignment is in place. Fix the cause below and run the same command again; nothing is duplicated." >&2
    else
      echo "       The role and service principal are in place. Running the same command again creates a new secret and revokes this one." >&2
    fi
  fi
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
        *consent_required*)
          echo "       Open the consent link on the dashboard's setup page as a tenant admin, accept, then run the same command again." >&2 ;;
        *federation_pending*)
          echo "       Entra can take a minute or two to apply a new federated credential. Wait a minute, then run the same command again." >&2 ;;
        *consent_access_pending*)
          echo "       Azure can take a minute to apply a new role assignment. Wait a minute, then run the same command again." >&2 ;;
      esac
      ;;
  esac
}

main "$@"
