import json
import os
import re
import tempfile
from contextlib import contextmanager
from typing import ClassVar

from api.cloud_providers import endpoints
from api.cloud_providers.adapters.base import (
    BindingMismatch,
    IdentityCallbackAdapter,
    IdentityError,
    OnboardingRejected,
    ProvisioningUnavailable,
    demo_suffix,
    demo_vm_host_lines,
)
from api.cloud_providers.gcp.terraform import LAYOUT
from shared.cloud_catalog import is_vm

_PROJECT_ID = re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]")
_RUN_REGION_CODES = {"us-central1": "uc", "europe-west1": "ew", "asia-south1": "el"}
WEB_IDENTITY = "web_identity"
_CLUSTER_ID = re.compile(r"projects/(?P<project>[a-z][a-z0-9-]{4,28}[a-z0-9])/locations/(?P<location>[a-z0-9-]{2,40})"
                         r"/clusters/(?P<name>[a-z]([-a-z0-9]{0,38}[a-z0-9])?)")
_SERVICE_ACCOUNT = re.compile(
    r"[a-z][a-z0-9-]{4,28}[a-z0-9]@(?P<project>[a-z][a-z0-9-]{4,28}[a-z0-9])\.iam\.gserviceaccount\.com"
)


def _issuer_configured() -> bool:
    from api.services import oidc_issuer

    return oidc_issuer.configured()


class GcpAdapter(IdentityCallbackAdapter):
    """Keyless: Launchpad's OIDC issuer, a workload identity pool and one provider per infrastructure
    in the customer's project (api/cloud_providers/gcp/federation.py). Mock-verified only."""

    provider_id = "gcp"
    policy_module_path = "api.cloud_providers.gcp.policy_data"
    terraform_layout = LAYOUT
    # v5 adds launchpad-builder, the build source bucket and roles/cloudbuild.builds.editor.
    in_account_build_min_policy_version = 5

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
        deployer = f"{self.policy_module().service_account_ids()['deployer']}@{project_id}.iam.gserviceaccount.com"
        if not match or match.group("project") != project_id or email != deployer:
            raise IdentityError(
                "identity.service_account_email must be the infrastructure project's launchpad-deployer"
            )
        public = {"project_id": project_id, "service_account_email": email}
        number = identity.get("project_number")
        if number not in (None, ""):
            if not re.fullmatch(r"\d{1,20}", str(number)):
                raise IdentityError("identity.project_number must be numeric")
            public["project_number"] = str(number)
        if credentials:
            raise IdentityError("Google Cloud onboarding sends no credentials")
        if identity.get("trust_mode") == WEB_IDENTITY:
            if "project_number" not in public:
                raise IdentityError("identity.project_number is required")
            if not _issuer_configured():
                raise IdentityError("this Launchpad deployment has no OIDC issuer for keyless onboarding")
            public["trust_mode"] = WEB_IDENTITY
            public["workload_identity_provider"] = str(identity.get("workload_identity_provider") or "")
            public["state_bucket"] = str(identity.get("state_bucket") or "")
        return public, None

    def check_binding(self, infra, public) -> None:
        """Before the onboarding token is burned: the reported provider and bucket are the ones this
        infrastructure's names derive to, and (real mode) Launchpad can exchange a token through them."""
        from api.cloud_providers.gcp import federation

        if public.get("trust_mode") != WEB_IDENTITY:
            if not infra.is_mock and self.provisions_for_real(infra.compute_type):
                raise OnboardingRejected(400, {
                    "error": "Google Cloud needs keyless access: run the current setup command from the dashboard"})
            return
        policy = self.policy_module()
        if public["workload_identity_provider"] != federation.provider_name(public["project_number"], infra.id):
            raise OnboardingRejected(400, {"error": "identity.workload_identity_provider is not this infrastructure's provider"})
        if public["state_bucket"] != policy.state_bucket(public["project_id"]):
            raise OnboardingRejected(400, {"error": "identity.state_bucket is not this project's Terraform state bucket"})
        if infra.is_mock or not self.provisions_for_real(infra.compute_type):
            return
        try:
            token = federation.TokenCache().get(infra.id, public["project_number"], public["service_account_email"])
        except federation.FederationError as e:
            raise OnboardingRejected(409, {"error": str(e), "code": "federation_pending",
                                           "retry_after_seconds": 30}) from None
        try:
            federation.verify_bucket_owner(public["state_bucket"], public["project_number"], token.token)
        except federation.FederationError as e:
            raise OnboardingRejected(409, {"error": str(e), "code": "state_bucket_unverified"}) from None

    def default_trust_mode(self):
        return WEB_IDENTITY if _issuer_configured() else None

    def real_path_configured(self) -> bool:
        """GCP's only real trust is keyless: it needs Launchpad's OIDC issuer."""
        return _issuer_configured()

    def apply_policy_refresh(self, infra, data) -> None:
        """A refresh run that set up keyless access moves an infrastructure connected before it, once
        Launchpad has exchanged a token through the new provider (real mode)."""
        from api.cloud_providers.gcp import federation
        from api.models.infrastructure import Infrastructure

        identity = dict(infra.provider_identity or {})
        if str(data.get("trust_mode") or "") != WEB_IDENTITY or identity.get("trust_mode") == WEB_IDENTITY:
            return
        if not _issuer_configured():
            raise OnboardingRejected(409, {"error": "This Launchpad deployment has no OIDC issuer to switch to.",
                                           "code": "web_identity_unavailable"})
        number = str(data.get("project_number") or "")
        if not re.fullmatch(r"\d{1,20}", number):
            raise OnboardingRejected(400, {"error": "project_number must be numeric"})
        if identity.get("project_number") not in (None, "", number):
            raise OnboardingRejected(403, {"error": "project_number does not match this infrastructure's project"})
        project = self.terraform_scope(infra)
        identity.update(
            project_id=project, project_number=number, trust_mode=WEB_IDENTITY,
            service_account_email=identity.get("service_account_email")
            or f"{self.policy_module().service_account_ids()['deployer']}@{project}.iam.gserviceaccount.com",
            workload_identity_provider=federation.provider_name(number, infra.id),
            state_bucket=self.policy_module().state_bucket(project),
        )
        if not infra.is_mock and self.provisions_for_real(infra.compute_type):
            try:
                federation.TokenCache().get(infra.id, number, identity["service_account_email"])
            except federation.FederationError as e:
                raise OnboardingRejected(409, {"error": str(e), "code": "federation_pending",
                                               "retry_after_seconds": 30}) from None
        Infrastructure.objects.filter(id=infra.id).update(provider_identity=identity)

    def trust_status(self, infra):
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        status = {"mode": identity.get("trust_mode") or "none", "default_mode": self.default_trust_mode() or "none"}
        if self.default_trust_mode() == WEB_IDENTITY:
            from api.services import oidc_issuer

            try:
                status["issuer"] = oidc_issuer.issuer()
            except oidc_issuer.OidcIssuerError:
                return status
            status["subject"] = self.policy_module().subject(infra.id)
        return status

    def _deployer_token(self, infra):
        from api.cloud_providers.gcp import federation
        from api.services.provisioning_messages import (
            GCP_NEVER_CONNECTED,
            GCP_NO_CREDENTIAL,
        )

        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        if identity.get("trust_mode") != WEB_IDENTITY or not identity.get("project_number"):
            # Only an infrastructure the setup command once connected can be "connected before keyless
            # access"; one whose command never ran has nothing in the project and nothing to refresh.
            if not infra.is_cloud_authenticated and not identity.get("project_number"):
                raise ProvisioningUnavailable(GCP_NEVER_CONNECTED)
            raise ProvisioningUnavailable(GCP_NO_CREDENTIAL)
        try:
            return federation.CACHE.get(infra.id, identity["project_number"], identity["service_account_email"])
        except federation.FederationError as e:
            raise ProvisioningUnavailable(str(e)) from None

    def provisioning_credentials(self, infra) -> dict:
        return {"GOOGLE_OAUTH_ACCESS_TOKEN": self._deployer_token(infra).token}

    @contextmanager
    def terraform_session(self, infra, credentials):
        """The google provider and the gcs backend refresh their own tokens from an external_account
        credential whose subject token comes from a loopback endpoint, so a long apply never runs on an
        expired token. The file names only that endpoint and the deployer; it holds no key."""
        from api.cloud_providers.gcp import federation
        from api.services.oidc_token_server import serve_tokens

        identity = infra.provider_identity
        number, account = identity["project_number"], identity["service_account_email"]
        audience = federation.audience(number, infra.id)
        with serve_tokens(self.policy_module().subject(infra.id), audience) as endpoint:
            config = {
                "type": "external_account",
                "audience": audience,
                "subject_token_type": federation.JWT_TOKEN_TYPE,
                "token_url": federation.sts_url(),
                "service_account_impersonation_url": (
                    f"{federation.iam_credentials_url()}/projects/-/serviceAccounts/{account}:generateAccessToken"
                ),
                "credential_source": {
                    "url": endpoint.url,
                    "headers": {"Authorization": f"Bearer {endpoint.bearer}"},
                    "format": {"type": "json", "subject_token_field_name": "value"},
                },
            }
            directory = "/dev/shm" if os.path.isdir("/dev/shm") else None
            handle, path = tempfile.mkstemp(prefix="lp-gcp-", suffix=".json", dir=directory)
            try:
                with os.fdopen(handle, "w") as f:
                    json.dump(config, f)
                env = {k: v for k, v in credentials.items() if k != "GOOGLE_OAUTH_ACCESS_TOKEN"}
                env.update(GOOGLE_APPLICATION_CREDENTIALS=path, GOOGLE_EXTERNAL_ACCOUNT_BEARER=endpoint.bearer)
                yield env
            finally:
                os.unlink(path)

    def ensure_state_backend(self, infra, credentials) -> None:
        """The script creates the bucket (Launchpad's role cannot create buckets). Before every run,
        check it exists and belongs to this project, so state never lands in a look-alike bucket."""
        from api.cloud_providers.gcp import federation

        try:
            federation.verify_bucket_owner(self.terraform_identity(infra)["state_bucket"],
                                           infra.provider_identity["project_number"],
                                           credentials["GOOGLE_OAUTH_ACCESS_TOKEN"])
        except federation.FederationError as e:
            raise ProvisioningUnavailable(str(e)) from None

    def runtime_context(self, infra, environment) -> dict:
        from api.cloud_providers.gcp.policy_data import service_account_ids
        from api.cloud_providers.terraform_layout import resource_name

        project, region = self.terraform_scope(infra), infra.region
        return {
            "infra_id": str(infra.id),
            "project": project,
            "region": region,
            "runtime_sa": f"{service_account_ids()['runtime']}@{project}.iam.gserviceaccount.com",
            "network": environment.vpc_id,
            "subnetwork": f"projects/{project}/regions/{region}/subnetworks/{resource_name(infra.id)}-workloads",
            "run_base": endpoints.url("gcp", "run"),
            "run_regional_base": endpoints.url("gcp", "run_regional", region=region),
            "logging_base": endpoints.url("gcp", "logging"),
            "monitoring_base": endpoints.url("gcp", "monitoring"),
        }

    def runtime_token(self, infra, audience) -> str:
        return self._deployer_token(infra).token

    def cluster_access(self, infra, environment) -> dict:
        """Short-lived GKE API access: the cluster's endpoint and CA from the container API, and the
        deployer's access token as the bearer (GKE accepts Google OAuth tokens)."""
        import requests
        from api.services import provisioning_messages as msg

        match = _CLUSTER_ID.fullmatch(str(environment.cluster_arn or ""))
        if not match or match["project"] != self.terraform_scope(infra):
            raise ProvisioningUnavailable(msg.CLUSTER_NOT_IN_SCOPE)
        token = self._deployer_token(infra)
        try:
            response = requests.get(f"{endpoints.url('gcp', 'container')}/v1/{match.group(0)}",
                                    headers={"Authorization": f"Bearer {token.token}"}, timeout=15)
        except requests.RequestException as e:
            raise ProvisioningUnavailable(f"Reading the GKE cluster failed: {type(e).__name__}") from None
        if response.status_code != 200:
            raise ProvisioningUnavailable(f"Reading the GKE cluster failed (HTTP {response.status_code})")
        try:
            cluster = response.json()
            endpoint, ca_data = cluster["endpoint"], cluster["masterAuth"]["clusterCaCertificate"]
        except (ValueError, KeyError, TypeError):
            raise ProvisioningUnavailable("Reading the GKE cluster returned a malformed response") from None
        if not endpoint or not ca_data:
            raise ProvisioningUnavailable(msg.CLUSTER_CREDENTIAL_UNREADABLE)
        return {"endpoint": f"https://{endpoint}", "ca_data": ca_data, "token": token.token,
                "expires_at": int(token.expires_at)}

    def discovery_port(self):
        from api.cloud_providers.gcp.discovery import GcpDiscovery

        return GcpDiscovery(self)

    def teardown(self, infra):
        if self.teardown_is_simulated(infra) or not self.provisions_for_real(infra.compute_type):
            return super().teardown(infra)
        from api.cloud_providers.gcp.teardown import GcpTeardown

        return GcpTeardown(self, infra)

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

    _verified_buckets: ClassVar[dict] = {}
    BUCKET_RECHECK_SECONDS = 600

    def _verify_build_bucket(self, infra, bucket) -> None:
        """A look-alike source bucket in another project would receive the customer's source, and the
        builder would build whatever it holds: check the owner, at most every BUCKET_RECHECK_SECONDS."""
        import time

        from api.cloud_providers.gcp import federation

        key, now = (str(infra.id), bucket), time.monotonic()
        if now - self._verified_buckets.get(key, float("-inf")) < self.BUCKET_RECHECK_SECONDS:
            return
        try:
            federation.verify_bucket_owner(bucket, infra.provider_identity["project_number"],
                                           self._deployer_token(infra).token)
        except federation.FederationError:
            from api.services.provisioning_messages import GCP_NO_BUILD_BUCKET

            raise ProvisioningUnavailable(GCP_NO_BUILD_BUCKET) from None
        self._verified_buckets[key] = now

    def terraform_identity(self, infra) -> dict:
        policy, project = self.policy_module(), self.terraform_scope(infra)
        return {
            "state_bucket": policy.state_bucket(project),
            "build_bucket": policy.build_bucket(project),
            "builder_email": f"{policy.service_account_ids()['builder']}@{project}.iam.gserviceaccount.com",
        }

    def build_context(self, infra, environment) -> dict:
        """Cloud Build in the customer's project, running as launchpad-builder (policy v5)."""
        from api.services import provisioning_messages as msg

        if not self.builds_in_account(infra) or not getattr(environment, "build_project", None):
            raise ProvisioningUnavailable(msg.no_builder(self.label))
        identity = self.terraform_identity(infra)
        self._verify_build_bucket(infra, identity["build_bucket"])
        return {
            "project": self.terraform_scope(infra),
            "region": infra.region,
            "bucket": identity["build_bucket"],
            "builder_sa": identity["builder_email"],
            "cloudbuild_base": endpoints.url("gcp", "cloudbuild"),
            "logging_base": endpoints.url("gcp", "logging"),
            "storage_upload_base": f"{endpoints.url('gcp', 'storage')}/upload/storage/v1",
            "sts_base": endpoints.url("gcp", "sts"),
        }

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
