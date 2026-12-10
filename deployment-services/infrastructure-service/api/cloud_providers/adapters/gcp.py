import hashlib
import re

from api.cloud_providers.adapters.base import (
    BindingMismatch,
    IdentityCallbackAdapter,
    IdentityError,
    ProvisioningUnavailable,
    demo_suffix,
    demo_vm_host_lines,
)
from api.cloud_providers.gcp.terraform import LAYOUT
from shared.cloud_catalog import is_vm

_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_RUN_REGION_CODES = {"us-central1": "uc", "europe-west1": "ew", "asia-south1": "el"}
_SERVICE_ACCOUNT = re.compile(
    r"[a-z][a-z0-9-]{4,28}[a-z0-9]@(?P<project>[a-z][a-z0-9-]{4,28}[a-z0-9])\.iam\.gserviceaccount\.com"
)


class GcpAdapter(IdentityCallbackAdapter):
    provider_id = "gcp"
    policy_module_path = "api.cloud_providers.gcp.policy_data"
    terraform_layout = LAYOUT

    def normalize_code(self, raw) -> str:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("GCP project ID is required in the 'code' field for Google Cloud infrastructure.")
        value = raw.strip().lower()
        if not _PROJECT_ID.fullmatch(value):
            raise ValueError(
                "GCP project ID must be 6-30 characters: lowercase letters, digits and hyphens, "
                "starting with a letter."
            )
        return value

    def validate_identity(self, code, identity, credentials, *, is_mock):
        project_id = str(identity.get("project_id") or "").strip().lower()
        if project_id != code:
            raise BindingMismatch()
        email = str(identity.get("service_account_email") or "").strip().lower()
        match = _SERVICE_ACCOUNT.fullmatch(email)
        if not match or match.group("project") != project_id:
            raise IdentityError(
                "identity.service_account_email must be a service account of the infrastructure's project"
            )
        public = {"project_id": project_id, "service_account_email": email}
        number = identity.get("project_number")
        if number not in (None, ""):
            if not re.fullmatch(r"\d{1,20}", str(number)):
                raise IdentityError("identity.project_number must be numeric")
            public["project_number"] = str(number)
        return public, None

    def provisioning_credentials(self, infra) -> dict:
        from api.services.provisioning_messages import GCP_NO_CREDENTIAL

        raise ProvisioningUnavailable(GCP_NO_CREDENTIAL)

    def runtime_context(self, infra, environment) -> dict:
        from api.cloud_providers.gcp.policy_data import service_account_ids
        from api.cloud_providers.terraform_layout import resource_name

        project, region = self.terraform_scope(infra), infra.region
        return {
            "project": project,
            "region": region,
            "runtime_sa": f"{service_account_ids()['runtime']}@{project}.iam.gserviceaccount.com",
            "network": environment.vpc_id,
            "subnetwork": f"projects/{project}/regions/{region}/subnetworks/{resource_name(infra.id)}-workloads",
            "run_base": "https://run.googleapis.com",
            "logging_base": "https://logging.googleapis.com",
            "monitoring_base": "https://monitoring.googleapis.com",
        }

    def runtime_token(self, infra, audience) -> str:
        return self.provisioning_credentials(infra)

    def cluster_access(self, infra, environment) -> dict:
        return self.provisioning_credentials(infra)

    def terraform_scope(self, infra) -> str:
        return self.normalize_code(infra.code)

    def exit_context(self, infra) -> dict:
        policy = self.policy_module()
        accounts = policy.service_account_ids()
        project = infra.code or "<project id>"
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}

        def listed(items):
            return ", ".join(f"`{item}`" for item in items)

        return {
            "project_id": project,
            "deployer_email": identity.get("service_account_email")
            or f"{accounts['deployer']}@{project}.iam.gserviceaccount.com",
            "runtime_email": f"{accounts['runtime']}@{project}.iam.gserviceaccount.com",
            "deployer_roles": listed(policy.deployer_project_roles(infra.compute_type)),
            "runtime_roles": listed(policy.runtime_project_roles(infra.compute_type)),
            "apis": listed(policy.apis()),
        }

    def terraform_identity(self, infra) -> dict:
        project = self.terraform_scope(infra)
        return {"state_bucket": f"lp-tfstate-{hashlib.sha256(project.encode()).hexdigest()[:20]}"}

    def demo_names(self, infra, region, compute_type):
        project = infra.code
        name = f"lp-{demo_suffix(infra.id)}"
        if compute_type == "cloud_run":
            cluster = f"projects/{project}/locations/{region}"
            endpoint = f"{name}-{demo_suffix(name, 10)}-{_RUN_REGION_CODES.get(region, 'uc')}.a.run.app"
        elif is_vm(compute_type):
            cluster = f"projects/{project}/zones/{region}-b/instances/{name}-vm"
            octets = bytes.fromhex(demo_suffix(f"ip:{infra.id}", 6))
            endpoint = f"34.{octets[0]}.{octets[1]}.{max(octets[2], 1)}"
        else:
            cluster = f"projects/{project}/locations/{region}/clusters/{name}"
            octets = bytes.fromhex(demo_suffix(f"ip:{infra.id}", 6))
            endpoint = f"34.{octets[0]}.{octets[1]}.{max(octets[2], 1)}"
        return {
            "name": name,
            "network": f"projects/{project}/global/networks/{name}-vpc",
            "cluster": cluster,
            "registry": f"{region}-docker.pkg.dev/{project}/{name}",
            "endpoint": endpoint,
        }

    def demo_database_host(self, db, region, account_id, suffix):
        octets = bytes.fromhex(demo_suffix(f"db:{db.id}", 6))
        return f"10.{octets[0] % 64 + 64}.{octets[1]}.{max(octets[2], 2)}"

    def demo_secret_ref(self, db, region, account_id, suffix):
        return f"projects/{account_id}/secrets/launchpad-{db.name}-{suffix}"

    def demo_stage_lines(self, infra, region, names):
        lines = [
            f"[MOCK] project {infra.code}: enabling container, artifactregistry, compute and sqladmin APIs",
            f"[MOCK] creating VPC network {names['name']}-vpc",
        ]
        if infra.compute_type == "cloud_run":
            lines.append(f"[MOCK] creating Serverless VPC Access connector {names['name']}-conn in {region}")
        elif is_vm(infra.compute_type):
            lines.append(f"[MOCK] creating Compute Engine VM {names['name']}-vm (e2-small) in {region}-b")
            lines.append(f"[MOCK] reserving static external IP {names['endpoint']}")
            lines += demo_vm_host_lines(names["endpoint"])
        else:
            lines.append(f"[MOCK] creating GKE Autopilot cluster {names['name']} in {region}")
            lines.append(f"[MOCK] reserving load balancer IP {names['endpoint']}")
        lines.append(f"[MOCK] creating Artifact Registry repository {names['registry']}")
        return lines
