"""User-facing messages of the GCP/Azure provisioning path. log_redaction allowlists exactly
these, so keep every message that reaches Environment.error_message here."""
import re

GCP_NO_CREDENTIAL = (
    "Google Cloud onboarding stores no credential yet (a service account key or Workload Identity "
    "Federation is still to come), so Launchpad cannot run Terraform in this project."
)
AZURE_NO_SECRET = "Azure has no sealed client secret for this infrastructure: re-run the onboarding script"
AZURE_NO_RESOURCE_GROUP = "Azure provisioning needs the resource group the onboarding script scoped Launchpad to"
STATE_ACCOUNT_FAILED = "The Terraform state storage account failed to provision"
STATE_ACCOUNT_TIMEOUT = "Timed out waiting for the Terraform state storage account"

CLUSTER_NOT_IN_SCOPE = "The cluster is not inside the subscription and resource group Launchpad was connected to"
CLUSTER_CREDENTIAL_UNREADABLE = "The cluster's user credential could not be read"
NO_CLUSTER = "This infrastructure has no Kubernetes cluster yet"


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


def real_provisioning_off(label):
    return f"Refusing to run Terraform for {label}: real provisioning is not enabled for this provider"


_LABEL = r"(?:AWS|Google Cloud|Azure)"
MARKER_PATTERNS = (
    re.escape(GCP_NO_CREDENTIAL),
    re.escape(AZURE_NO_SECRET),
    re.escape(AZURE_NO_RESOURCE_GROUP),
    re.escape(STATE_ACCOUNT_FAILED),
    re.escape(STATE_ACCOUNT_TIMEOUT),
    re.escape(CLUSTER_NOT_IN_SCOPE),
    re.escape(CLUSTER_CREDENTIAL_UNREADABLE),
    re.escape(NO_CLUSTER),
    re.escape(NO_REGISTRY),
    re.escape(NO_ENVIRONMENT),
    _LABEL + r" has no serverless runtime for this infrastructure",
    _LABEL + r" has no Kubernetes cluster access",
    r"Reading the cluster's user credential failed \(HTTP \d{3}\)",
    _LABEL + r" has no (?:real provisioning credential|Terraform state backend bootstrap)",
    r"Azure sign-in for the Launchpad service principal failed \(HTTP \d{3}\)",
    r"Creating the Terraform state backend failed: [A-Za-z]+(?: [a-z]+)? \(HTTP \d{3}\)",
    r"Nothing was rolled back: resources already created stay in your " + _LABEL
    + r" account until you destroy this infrastructure\.",
    r"Resources may remain in your " + _LABEL + r" account\.",
    r"Refusing to run Terraform for " + _LABEL + r": real provisioning is not enabled for this provider",
)
