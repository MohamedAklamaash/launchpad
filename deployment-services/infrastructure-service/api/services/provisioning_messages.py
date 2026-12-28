"""User-facing messages of the GCP/Azure provisioning path. log_redaction allowlists exactly
these, so keep every message that reaches Environment.error_message here."""
import re

GCP_NEVER_CONNECTED = (
    "This Google Cloud infrastructure was never connected: the setup command has not been run, so nothing exists "
    "in your project. Run the setup command from the dashboard, or delete the infrastructure to remove Launchpad's record"
)
GCP_NO_CREDENTIAL = (
    "This Google Cloud infrastructure was connected before keyless access (Workload Identity Federation): "
    "run the Refresh policy command from the dashboard to give Launchpad access"
)
GCP_NO_BUILD_BUCKET = (
    "The build source bucket the setup command creates in your project is missing, unreadable or not in your "
    "project: re-run the Refresh policy command from the dashboard"
)
GCP_NO_STATE_BUCKET = (
    "The Terraform state bucket the setup command creates in your project is missing, unreadable or not in your project: "
    "re-run the setup command from the dashboard"
)
AZURE_NO_SECRET = "Azure has no sealed client secret for this infrastructure: re-run the onboarding script"
AZURE_NO_PLATFORM_APP = (
    "Azure consent onboarding needs Launchpad's Azure app (AZURE_PLATFORM_CLIENT_ID and "
    "AZURE_PLATFORM_CERTIFICATE), which this deployment does not have configured"
)
NO_OIDC_ISSUER = (
    "This infrastructure trusts Launchpad's OIDC issuer, which this deployment does not have configured "
    "(LAUNCHPAD_OIDC_ISSUER and LAUNCHPAD_OIDC_SIGNING_KEYS)"
)
AZURE_NO_RESOURCE_GROUP = "Azure provisioning needs the resource group the onboarding script scoped Launchpad to"
STATE_ACCOUNT_FAILED = "The Terraform state storage account failed to provision"
STATE_ACCOUNT_TIMEOUT = "Timed out waiting for the Terraform state storage account"

CLUSTER_NOT_IN_SCOPE = "The cluster is not inside the subscription and resource group Launchpad was connected to"
CLUSTER_CREDENTIAL_UNREADABLE = "The cluster's user credential could not be read"
NO_CLUSTER = "This infrastructure has no Kubernetes cluster yet"


def no_builder(label):
    return f"{label} has no in-account image builder for this infrastructure yet"


def no_cluster_access(label):
    return f"{label} has no Kubernetes cluster access"


def cluster_credential_failed(status):
    return f"Reading the cluster's user credential failed (HTTP {status})"

NO_REGISTRY = "This infrastructure has no container registry yet"
NO_ENVIRONMENT = "This infrastructure has no active environment yet"


def no_runtime(label):
    return f"{label} has no serverless runtime for this infrastructure"


def no_credential(label):
    return f"{label} has no real provisioning credential"


def no_state_backend(label):
    return f"{label} has no Terraform state backend bootstrap"


def sign_in_failed(status):
    return f"Azure sign-in for the Launchpad service principal failed (HTTP {status})"


def state_backend_failed(code, status):
    return f"Creating the Terraform state backend failed: {code} (HTTP {status})"


def not_rolled_back(label):
    return (
        f"Nothing was rolled back: resources already created stay in your {label} account "
        "until you destroy this infrastructure."
    )


def may_remain(label):
    return f"Resources may remain in your {label} account."


BYO_NO_TOKEN = "Kubernetes has no sealed ServiceAccount token for this infrastructure: re-run the onboarding script"
BYO_CREDENTIAL_UNREADABLE = "The sealed ServiceAccount token could not be opened with the configured encryption keys"
BYO_NO_IDENTITY = "This infrastructure has no Kubernetes API server, CA or namespace: re-run the onboarding script"
BYO_NO_REGISTRY = (
    "This cluster has no container registry: re-run the onboarding script with LAUNCHPAD_REGISTRY, "
    "LAUNCHPAD_REGISTRY_USERNAME and LAUNCHPAD_REGISTRY_PASSWORD"
)
BYO_TOKEN_REJECTED = "The cluster rejected the Launchpad ServiceAccount token (HTTP 401): re-run the onboarding script"
BYO_TLS_FAILED = "The API server's certificate did not verify against the CA the onboarding script reported"
BYO_TLS_NAME_MISMATCH = (
    "The API server's certificate is not issued for the host name Launchpad was given: the address "
    "in LAUNCHPAD_API_SERVER must be one of the names in the certificate"
)
BYO_UNREACHABLE = "The cluster's API server did not answer over HTTPS within the timeout"
BYO_CONNECTION_REFUSED = "The cluster's API server refused the connection on that address and port"
BYO_CONNECTION_RESET = "The connection to the cluster's API server was closed before it answered"
BYO_AGENT_OFFLINE = (
    "The Launchpad agent in your cluster has not checked in: its Deployment is not running or your cluster "
    "cannot reach Launchpad over HTTPS"
)
BYO_AGENT_MODE_NO_DIRECT_ACCESS = (
    "This cluster is connected in agent mode: Launchpad never dials its API server, so there is no direct access to hand out"
)
BYO_AGENT_WAITING = "Waiting for the Launchpad agent in your cluster to connect (apply the agent Deployment the connect command printed)"
BYO_AGENT_TIMEOUT = "The Launchpad agent in your cluster did not answer a command within the timeout"
BYO_AGENT_NOT_INSTALLED = "This infrastructure is in agent mode but has no agent key: re-run the onboarding script"
BYO_AGENT_CONNECTED_LATE = (
    "The Launchpad agent did not connect within the wait: apply the agent Deployment the connect command "
    "printed, then click Reprovision"
)
BYO_FORBIDDEN = (
    "The cluster knows the Launchpad ServiceAccount but refused it (HTTP 403): its Role or RoleBinding is "
    "missing. Re-run the onboarding script to restore them"
)
BYO_FORGOTTEN = (
    "Launchpad forgot this cluster's ServiceAccount token. Your namespace and anything in it are "
    "untouched; see docs/ONBOARDING_KUBERNETES.md to remove the access or the namespace."
)
BYO_DISABLED = "Bring-your-own Kubernetes is not enabled on this platform (byo is not in REAL_PROVISIONING_PROVIDERS)"


def byo_unsafe_server(reason):
    return f"The cluster's API server address was refused: {reason}"


def byo_agent_refused(reason):
    short = re.sub(r"[^A-Za-z0-9 ,:/._()-]", "", str(reason or ""))[:120] or "no reason given"
    return f"The Launchpad agent in your cluster refused a command: {short}"


def byo_api_error(status):
    return f"The cluster's API server answered with an error (HTTP {status:03d})"


def byo_missing_grants(namespace, missing):
    return (
        f"The Launchpad Role in namespace {namespace} is missing: {', '.join(missing)}. "
        "Re-run the onboarding script to restore it."
    )


def byo_connected(version, namespace):
    return f"Connected to Kubernetes {version}; the Launchpad Role in namespace {namespace} covers every deploy call"


def resource_group_unreadable(resource_group, status_code):
    return (
        f"Launchpad's Azure app cannot read resource group {resource_group} yet (HTTP {status_code}): "
        "the role assignment may still be propagating"
    )


def resource_group_not_tagged(resource_group):
    return (
        f"Resource group {resource_group} is not tagged for this infrastructure: run the setup or refresh "
        "command from this infrastructure's page in Launchpad"
    )


def real_provisioning_off(label):
    return f"Refusing to run Terraform for {label}: real provisioning is not enabled for this provider"


_LABEL = r"(?:AWS|Google Cloud|Azure|Your Kubernetes cluster)"
_K8S_NAME = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
MARKER_PATTERNS = (
    re.escape(GCP_NEVER_CONNECTED),
    re.escape(GCP_NO_CREDENTIAL),
    re.escape(GCP_NO_STATE_BUCKET),
    re.escape(GCP_NO_BUILD_BUCKET),
    (
        r"(?:The Google token exchange \(workload identity provider\)|Reading the workload identity pool|Impersonating "
        r"[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z][a-z0-9-]{4,28}[a-z0-9]\.iam\.gserviceaccount\.com|Reading the GKE cluster) "
        r"(?:failed(?: \(HTTP \d{3}\)|: [A-Za-z]+)|returned (?:no token|a malformed response))"
    ),
    r"The Google token exchange returned no token",
    r"Launchpad refuses this workload identity pool: [A-Za-z0-9 :;,'.()_-]+\. Re-run the setup command from the dashboard\.",
    re.escape(AZURE_NO_SECRET),
    re.escape(AZURE_NO_PLATFORM_APP),
    re.escape(NO_OIDC_ISSUER),
    re.escape(AZURE_NO_RESOURCE_GROUP),
    re.escape(STATE_ACCOUNT_FAILED),
    re.escape(STATE_ACCOUNT_TIMEOUT),
    re.escape(CLUSTER_NOT_IN_SCOPE),
    re.escape(CLUSTER_CREDENTIAL_UNREADABLE),
    re.escape(NO_CLUSTER),
    re.escape(NO_REGISTRY),
    re.escape(NO_ENVIRONMENT),
    re.escape(BYO_NO_TOKEN),
    re.escape(BYO_CREDENTIAL_UNREADABLE),
    re.escape(BYO_NO_IDENTITY),
    re.escape(BYO_NO_REGISTRY),
    re.escape(BYO_TOKEN_REJECTED),
    re.escape(BYO_TLS_FAILED),
    re.escape(BYO_TLS_NAME_MISMATCH),
    re.escape(BYO_UNREACHABLE),
    re.escape(BYO_CONNECTION_REFUSED),
    re.escape(BYO_CONNECTION_RESET),
    re.escape(BYO_FORBIDDEN),
    re.escape(BYO_AGENT_OFFLINE),
    re.escape(BYO_AGENT_TIMEOUT),
    re.escape(BYO_AGENT_WAITING),
    re.escape(BYO_AGENT_MODE_NO_DIRECT_ACCESS),
    re.escape(BYO_AGENT_NOT_INSTALLED),
    re.escape(BYO_AGENT_CONNECTED_LATE),
    r"The Launchpad agent in your cluster refused a command: [A-Za-z0-9 ,:/._()-]{1,120}",
    re.escape(BYO_DISABLED),
    re.escape(BYO_FORGOTTEN),
    r"The cluster's API server address was refused: [A-Za-z ,'()-]+",
    r"The cluster's API server answered with an error \(HTTP \d{3}\)",
    r"The Launchpad Role in namespace " + _K8S_NAME + r" is missing: [a-z/, ]+\. Re-run the onboarding script to restore it\.",
    r"Connected to Kubernetes v[0-9A-Za-z.+-]+; the Launchpad Role in namespace " + _K8S_NAME
    + r" covers every deploy call",
    _LABEL + r" has no serverless runtime for this infrastructure",
    _LABEL + r" has no Kubernetes cluster access",
    _LABEL + r" has no in-account image builder for this infrastructure yet",
    r"Reading the cluster's user credential failed \(HTTP \d{3}\)",
    _LABEL + r" has no (?:real provisioning credential|Terraform state backend bootstrap)",
    r"Azure sign-in for the Launchpad service principal failed \(HTTP \d{3}\)",
    r"Creating the Terraform state backend failed: [A-Za-z]+(?: [a-z]+)? \(HTTP \d{3}\)",
    r"Nothing was rolled back: resources already created stay in your " + _LABEL
    + r" account until you destroy this infrastructure\.",
    r"Resources may remain in your " + _LABEL + r" account\.",
    r"Refusing to run Terraform for " + _LABEL + r": real provisioning is not enabled for this provider",
)
