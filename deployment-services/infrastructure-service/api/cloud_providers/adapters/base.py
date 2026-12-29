import hashlib
import importlib
from contextlib import contextmanager
from typing import ClassVar

from django.conf import settings
from shared.cloud_catalog import BETA, GA, STATUS_LABELS, get_provider, is_vm
from shared.tag_contract import tags_for


class OnboardingRejected(Exception):
    def __init__(self, status_code, body):
        super().__init__(body.get("error"))
        self.status_code = status_code
        self.body = body

    @classmethod
    def from_response(cls, response):
        return cls(response.status_code, dict(response.data))


class BindingMismatch(Exception):
    pass


class IdentityError(ValueError):
    pass


class ProvisioningUnavailable(Exception):
    pass


class CloudProviderAdapter:
    provider_id = None
    policy_module_path = None
    provisions_environment = False
    uses_platform_edge = False
    # Default app URL from a CDN in the customer's own account, in front of the environment's
    # load balancer (AWS: CloudFront). Computes that get it, and the policy version whose grants
    # it needs: an infrastructure onboarded earlier keeps its plain load-balancer URL until it
    # re-runs the Refresh policy script.
    app_cdn_computes: tuple = ()
    app_cdn_min_policy_version: int | None = None
    terraform_layout = None
    # provisioning_credentials keys whose values are flags, not secrets: kept out of log redaction.
    non_secret_env: ClassVar[frozenset] = frozenset()
    # A GA provider whose real path the operator still turns on per deployment (REAL_PROVISIONING_PROVIDERS),
    # because it reaches infrastructure Launchpad does not create (a cluster the customer brings).
    requires_operator_opt_in = False
    # An onboarded infrastructure may be reconnected: the owner gets a fresh single-use onboarding
    # token and re-runs the connect script, whose callback replaces the stored identity and
    # credential in place (a revoked token, a new registry, another ingress namespace). Providers
    # whose onboarding creates cloud resources keep the token refused once onboarded.
    reconnectable = False

    @property
    def catalog(self):
        return get_provider(self.provider_id)

    @property
    def label(self):
        return self.catalog.label

    def available(self) -> bool:
        """GA providers everywhere (unless they require the operator's opt-in); Beta providers on demo
        deployments, and in production when the operator lists them in REAL_PROVISIONING_PROVIDERS and
        this deployment can reach them for real."""
        if bool(getattr(settings, "DEMO_MODE", False)):
            return True
        if self.catalog.status == GA and not self.requires_operator_opt_in:
            return True
        return self.provider_id in settings.REAL_PROVISIONING_PROVIDERS and self.real_path_configured()

    def real_path_configured(self) -> bool:
        """Whether this deployment has what the provider's real trust needs (an issuer, an app...)."""
        return False

    def unavailable_message(self) -> str:
        status = self.catalog.status
        if status == GA:
            return f"{self.label} is not enabled on this deployment: the operator has not turned it on."
        note = " (live and real-capable, not yet verified on a real account)" if status == BETA else ""
        return f"{self.label} is in {STATUS_LABELS.get(status, status)}{note} and is not enabled on this deployment."

    def databases_enabled(self, compute_type):
        """Whether managed databases can be created on this compute type, or None when the frontend's own
        registry decides."""
        return

    def compute_enabled(self, compute_type) -> bool:
        if is_vm(compute_type):
            if getattr(settings, "DEMO_MODE", False):
                return True
            return bool(getattr(settings, "VM_ENABLED", False)) and self.provisions_for_real(compute_type)
        return True

    def normalize_code(self, raw) -> str:
        raise NotImplementedError

    def resolve_region(self, region, metadata):
        ids = self.catalog.region_ids()
        if region is None:
            raise ValueError(f"region is required for {self.label}. Must be one of: {', '.join(ids)}.")
        if region not in ids:
            raise ValueError(f"Invalid region for {self.label}. Must be one of: {', '.join(ids)}.")
        return region, metadata

    def check_platform_ready(self) -> None:
        return None

    def platform_principal(self):
        return None, None

    def policy_module(self):
        try:
            return importlib.import_module(self.policy_module_path)
        except ImportError:
            return None

    def current_policy_version(self):
        module = self.policy_module()
        return module.current_version() if module is not None else None

    def required_policy_version(self, compute_type):
        module = self.policy_module()
        return module.required_version_for(compute_type) if module is not None else None

    def parse_reported_policy_version(self, raw):
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            return None
        if value < 1:
            return None
        ceiling = self.current_policy_version()
        return min(value, ceiling) if ceiling is not None else None

    def binding_matches(self, infra, account_id) -> bool:
        return str(infra.code) == str(account_id)

    def refuse_provisioning(self, infra):
        from api.views.aws_availability import demo_infrastructure_rejection

        refused = demo_infrastructure_rejection(infra)
        if refused is not None:
            return OnboardingRejected.from_response(refused)
        if not self.available():
            return OnboardingRejected(409, {
                "error": self.unavailable_message(),
                "code": "provider_beta_unavailable",
            })
        return None

    def complete_onboarding(self, data, infra) -> dict:
        raise NotImplementedError

    def default_trust_mode(self):
        """The trust mode new infrastructures are offered, for providers with more than one."""

    def onboarding_extras(self, infra) -> dict:
        """Extra one-time values for the create / reissue-token response (e.g. a consent link)."""
        return {}

    def consent_status(self, infra):
        return None

    def trust_status(self, infra):
        """How Launchpad reaches this infrastructure, for the dashboard's setup and refresh commands
        (providers with more than one trust mode), or None."""
        return

    def complete_consent(self, infra, nonce, params) -> str:
        from api.services.provider_consent import INVALID

        return INVALID

    def consent_return_url(self, infra, outcome):
        return None

    def check_binding(self, infra, public) -> None:
        """Checks beyond the payload itself, run before the onboarding token is burned."""

    def refresh_response_extras(self, infra, data) -> dict:
        """Extra fields for the policy-refresh callback's reply (e.g. a rotated agent credential the
        script must install). Called after apply_policy_refresh; default none."""
        return {}

    def apply_policy_refresh(self, infra, data) -> None:
        """Provider-specific effects of a policy-refresh callback; raises OnboardingRejected."""

    def database_refusal(self, infra, engine):
        if engine not in [e for e, _ in self.catalog.databases]:
            return f"{self.label} does not offer the {engine} engine."
        return None

    def database_options(self, engine):
        options = self.catalog.database_options.get(engine)
        if options is None:
            return None
        return tuple(options["versions"]), tuple(options["instance_classes"])

    def layout_for(self, compute_type):
        layout = self.terraform_layout
        return layout if layout is not None and compute_type in layout.compute else None

    def provisions_for_real(self, compute_type) -> bool:
        return self.layout_for(compute_type) is not None and self.provider_id in settings.REAL_PROVISIONING_PROVIDERS

    def provisioner_for(self, compute_type):
        """The real provisioner for this compute type, or None for the native AWS path."""
        if self.layout_for(compute_type) is None:
            return None
        from api.services.layout_provisioner import LayoutProvisioner

        return LayoutProvisioner(self)

    def brokers_runtime(self, compute_type) -> bool:
        """Whether application-service reaches this compute type through the internal broker
        (cluster-access, runtime operations) rather than with its own platform credentials."""
        return self.layout_for(compute_type) is not None

    def runtime_operation_kinds(self, operation) -> tuple:
        from api.cloud_providers.runtime_operations import operation_kinds

        return operation_kinds(self.provider_id, operation)

    def run_runtime_operation(self, infra, environment, operation, params):
        from api.cloud_providers.runtime_operations import execute

        return execute(self, infra, environment, operation, params)

    # The policy version whose grants let this provider's Terraform create the in-account
    # image builder; None while the provider has no builder module. Infrastructures behind
    # it keep their current root until the customer re-runs the onboarding script.
    in_account_build_min_policy_version = None

    def builds_in_account(self, infra) -> bool:
        floor = self.in_account_build_min_policy_version
        layout = self.layout_for(infra.compute_type)
        if floor is None or (layout is not None and "build" not in layout.roles):
            return False
        return infra.policy_version is not None and infra.policy_version >= floor

    def brokers_session_credentials(self, infra) -> bool:
        """Whether application-service gets this infrastructure's cloud session from the internal
        session-credentials broker, because only infrastructure-service can exercise its trust."""
        return False

    def session_credentials(self, infra, *, purpose, duration_seconds, policy=None) -> dict:
        from api.services import provisioning_messages as msg

        raise ProvisioningUnavailable(msg.no_credential(self.label))

    # Custom domains. cdn: the domain gets its own distribution in the customer's account,
    # with a certificate in this region (CloudFront requires us-east-1). alb: the legacy path
    # (certificate on the load balancer, CNAME to the platform zone's edge name). None: the
    # infrastructure has neither yet, so a claim is refused until its policy grants the CDN.
    cdn_certificate_region: str | None = None

    def custom_domain_mode(self, infra, environment) -> str | None:
        if environment is not None and getattr(environment, "app_domain", None):
            return "cdn"
        if self.uses_platform_edge_for(infra.compute_type):
            return "alb"
        return None

    def customer_dns(self, infra, *, credentials: dict, dev_mode: bool):
        """Writes a custom domain's records into the customer's own DNS zone, or None when the
        provider cannot (the dashboard then shows the records to add)."""
        return

    def app_cdn_enabled(self, infra) -> bool:
        if infra.compute_type not in self.app_cdn_computes or self.app_cdn_min_policy_version is None:
            return False
        return infra.policy_version is not None and infra.policy_version >= self.app_cdn_min_policy_version

    def uses_platform_edge_for(self, compute_type) -> bool:
        from api.services.platform_dns.legacy import platform_dns_enabled

        return (
            self.uses_platform_edge
            and platform_dns_enabled()
            and self.layout_for(compute_type) is None
        )

    def provisioning_credentials(self, infra) -> dict:
        from api.services import provisioning_messages as msg

        raise ProvisioningUnavailable(msg.no_credential(self.label))

    def ensure_state_backend(self, infra, credentials) -> None:
        from api.services import provisioning_messages as msg

        raise ProvisioningUnavailable(msg.no_state_backend(self.label))

    @contextmanager
    def terraform_session(self, infra, credentials):
        """The environment one Terraform run gets, built from provisioning_credentials. A provider
        whose credential is a short-lived token may swap it for something that refreshes for the
        length of the run (a loopback token endpoint, api/services/oidc_token_server.py)."""
        yield credentials

    def cluster_access(self, infra, environment) -> dict:
        from api.services import provisioning_messages as msg

        raise ProvisioningUnavailable(msg.no_cluster_access(self.label))

    def runtime_context(self, infra, environment) -> dict:
        from api.services import provisioning_messages as msg

        raise ProvisioningUnavailable(msg.no_runtime(self.label))

    def runtime_token(self, infra, audience) -> str:
        from api.services import provisioning_messages as msg

        raise ProvisioningUnavailable(msg.no_runtime(self.label))

    def build_context(self, infra, environment) -> dict:
        """Values the provider's in-account build operations render from (runtime_operations.json
        operations with "context": "build"): where builds run, the source store, the builder identity."""
        from api.services import provisioning_messages as msg

        raise ProvisioningUnavailable(msg.no_builder(self.label))

    def terraform_scope(self, infra) -> str:
        raise NotImplementedError

    def access_scope(self, infra) -> tuple:
        """What one grant of Launchpad's access covers: infrastructures with the same scope share it."""
        return (infra.code,)

    def exit_context(self, infra) -> dict:
        """Placeholder values for this provider's exit.json (exit export and evidence pack text)."""
        return {}

    def exit_template(self, infra) -> str:
        """Which exit data file (next to policy.json) describes this infrastructure's access."""
        return "exit.json"

    def exit_export_files(self, infra, environment, inventory) -> dict:
        from api.services import exit_render

        return exit_render.exit_files(self, infra, environment, inventory)

    def evidence_pack_files(self, infra) -> dict:
        from api.services import exit_render

        return exit_render.evidence_files(self, infra)

    def terraform_identity(self, infra) -> dict:
        return {}

    def terraform_context(self, infra) -> dict:
        from api.cloud_providers.terraform_layout import resource_name

        metadata = infra.metadata if isinstance(infra.metadata, dict) else {}
        return {
            "infra_id": str(infra.id),
            "name": resource_name(infra.id),
            "region": infra.region,
            "scope": self.terraform_scope(infra),
            "cidr": metadata.get("vpc_cidr", "10.0.0.0/16"),
            "compute_type": infra.compute_type,
            "labels": {"managed-by": "launchpad", **tags_for(self.provider_id, infra.id)},
            "in_account_build": self.builds_in_account(infra),
            **self.terraform_identity(infra),
        }

    def render_terraform(self, infra, databases=(), modules_source="./modules", *, teardown=False) -> str:
        from api.cloud_providers.terraform_layout import render_root

        layout = self.layout_for(infra.compute_type)
        if layout is None:
            raise ValueError(f"{self.label} has no Terraform layout for compute type {infra.compute_type!r}")
        ctx = self.terraform_context(infra)
        if teardown:
            ctx["deletion_protection"] = False
        return render_root(layout, ctx, databases, modules_source)

    # Read-only discovery of what already exists in the connected account
    # (api/cloud_providers/discovery.py). None: this provider has no DiscoveryPort yet.
    def discovery_port(self):
        return None

    def discovers(self) -> bool:
        return self.discovery_port() is not None

    # Safe actions on discovered resources (api/cloud_providers/actions.py). None: this provider
    # has none yet; the dashboard then shows no action buttons for it.
    def action_port(self):
        return None

    def action_credentials(self, infra) -> dict:
        """The provider-neutral credentials dict handed to ActionPort.perform, under a session
        name of its own so the provider's audit trail tells actions from inventory reads."""
        raise ProvisioningUnavailable(f"{self.label} has no actions yet.")

    def discovery_regions(self, infra) -> tuple:
        """The regions one run scans unless the user picks others: the infrastructure's own."""
        return (infra.region,) if infra.region else ()

    def discovery_credentials(self, infra) -> dict:
        """The provider-neutral credentials dict handed to DiscoveryPort.discover; the same
        short-lived session provisioning uses, never stored by the port."""
        return self.provisioning_credentials(infra)

    def teardown(self, infra):
        """The TeardownPort for this infrastructure (api/cloud_providers/teardown.py). Demo and
        mock infrastructures get the simulated one; a provider overrides this for its real path."""
        from api.cloud_providers.teardown import SimulatedTeardown, UnavailableTeardown

        if self.teardown_is_simulated(infra):
            return SimulatedTeardown(self.demo_teardown_resources)
        return UnavailableTeardown(f"{self.label} has no real teardown yet; delete the resources by hand.")

    def customer_verify_context(self, infra) -> dict | None:
        """What the customer-run removal/verify command needs once Launchpad's copy of the identity
        is purged (captured before purge_data). None: this provider has no customer verifier."""
        return None

    def customer_verify_command(self, infra_id, context: dict, report_url: str, token: str) -> str | None:
        """The ready-to-run command that removes what only the customer can and posts its
        --verify report back (docs/TEARDOWN.md, customer report)."""
        return None

    @staticmethod
    def teardown_is_simulated(infra) -> bool:
        from api.common.envs.application import app_config
        from shared.mode import is_dev_mode

        return bool(getattr(infra, "is_mock", False)) or is_dev_mode(app_config.mode)

    _DEMO_TEARDOWN_FIELDS = (
        "cluster_arn", "alb_arn", "target_group_arn", "ecr_repository_url", "build_project",
        "build_source_bucket", "build_log_group", "cdn_distribution_id", "vpc_id",
    )

    def demo_teardown_resources(self, infra) -> list:
        from api.cloud_providers.teardown import Resource

        environment = infra.environments.first()
        resources = [
            Resource(kind=f"{self.provider_id}:{name}", id=value, location=infra.region or "", owner="terraform")
            for name in self._DEMO_TEARDOWN_FIELDS
            if environment is not None and (value := getattr(environment, name, None))
        ]
        resources.append(Resource(
            kind=f"{self.provider_id}:access", id=f"launchpad-access-{infra.id}", owner="access", billable=False,
        ))
        return resources

    def demo_authenticate(self, infra) -> None:
        return None

    def demo_region(self, infra):
        return infra.region

    def demo_environment_outputs(self, infra, region, compute_type) -> dict:
        raise NotImplementedError

    def demo_database_outputs(self, db, region, account_id) -> dict:
        raise NotImplementedError

    def demo_provision_stages(self, infra, region, outputs, databases) -> list:
        return []

    def output_log_names(self, outputs) -> list:
        from api.cloud_providers.terraform_layout import output_log_names

        return output_log_names(key for key, value in outputs.items() if value is not None)


def demo_vm_host_lines(endpoint) -> list:
    return [
        "[MOCK] cloud-init: installing the Docker engine and the Caddy reverse proxy on :80 and :443",
        "[MOCK] the VM pulls images with its instance identity; no static credentials on the host",
        f"[MOCK] Docker host ready at {endpoint}",
    ]


def demo_suffix(value, length=8) -> str:
    return hashlib.sha256(str(value).encode()).hexdigest()[:length]


class SimulatedCloudAdapter(CloudProviderAdapter):
    provisions_environment = True
    engine_ports: ClassVar[dict] = {"postgres": 5432, "mysql": 3306, "redis": 6379}

    def demo_names(self, infra, region, compute_type) -> dict:
        raise NotImplementedError

    def demo_database_host(self, db, region, account_id, suffix) -> str:
        raise NotImplementedError

    def demo_secret_ref(self, db, region, account_id, suffix) -> str:
        raise NotImplementedError

    def demo_stage_lines(self, infra, region, names) -> list:
        raise NotImplementedError

    def demo_environment_outputs(self, infra, region, compute_type) -> dict:
        names = self.demo_names(infra, region, compute_type)
        return {
            "vpc_id": names["network"],
            "cluster_arn": names["cluster"],
            "alb_arn": None,
            "alb_dns": names["endpoint"],
            "alb_security_group_id": None,
            "target_group_arn": None,
            "ecr_repository_url": names["registry"],
            "ecs_task_execution_role_arn": None,
        }

    def demo_database_outputs(self, db, region, account_id) -> dict:
        mod = db.module_name()
        suffix = demo_suffix(db.environment_id)
        return {
            f"{mod}_endpoint": self.demo_database_host(db, region, account_id, suffix),
            f"{mod}_port": self.engine_ports[db.engine],
            f"{mod}_secret_arn": self.demo_secret_ref(db, region, account_id, suffix),
        }

    def demo_provision_stages(self, infra, region, outputs, databases) -> list:
        names = self.demo_names(infra, region, infra.compute_type)
        lines = [f"[MOCK] demo mode: simulating {self.label} in {region}; nothing is created in your account"]
        lines += self.demo_stage_lines(infra, region, names)
        mods = {db.module_name(): db for db in databases}
        for mod, db in mods.items():
            host = outputs.get(f"{mod}_endpoint")
            lines.append(f"[MOCK] database {db.name} ({db.engine}) ready at {host}")
        lines.append(f"[MOCK] endpoint {names['endpoint']}")
        lines.append("[MOCK] environment ACTIVE")
        return lines


class IdentityCallbackAdapter(SimulatedCloudAdapter):
    def binding_matches(self, infra, account_id) -> bool:
        try:
            return self.normalize_code(str(account_id)) == str(infra.code)
        except ValueError:
            return False

    def validate_identity(self, code, identity, credentials, *, is_mock):
        raise NotImplementedError

    def complete_onboarding(self, data, infra) -> dict:
        from api.models.infrastructure import Infrastructure
        from api.services import onboarding
        from api.services.provider_onboarding import (
            claim_provider_onboarding,
            seal_provider_credential,
        )
        from api.views.aws_availability import mock_script_rejection

        claimed = str(data.get("provider") or "").lower()
        if not claimed:
            raise OnboardingRejected(400, {"error": "Not an AWS infrastructure"})
        if claimed != self.provider_id:
            raise OnboardingRejected(400, {"error": "provider does not match this infrastructure"})
        refused = mock_script_rejection(data)
        if refused is not None:
            raise OnboardingRejected.from_response(refused)
        refused = self.refuse_provisioning(infra)
        if refused is not None:
            raise refused
        identity = data.get("identity")
        if not isinstance(identity, dict):
            raise OnboardingRejected(400, {"error": "identity is required"})
        try:
            public, secret = self.validate_identity(
                str(infra.code or "").strip().lower(), identity, data.get("credentials") or {},
                is_mock=infra.is_mock,
            )
        except IdentityError as e:
            raise OnboardingRejected(400, {"error": str(e)}) from None
        self.check_binding(infra, public)

        sealed = seal_provider_credential(secret) if secret else None
        if not claim_provider_onboarding(infra, public, sealed):
            raise onboarding.OnboardingTokenClaimFailed()
        infra.refresh_from_db()
        version = Infrastructure.parse_reported_policy_version(data.get("policy_version"), infra.cloud_provider)
        return onboarding.finish_onboarding(infra, policy_version=version)
