import json
import re
import shlex
import uuid
from contextlib import contextmanager

from api.cloud_providers.adapters.base import (
    IdentityCallbackAdapter,
    IdentityError,
    OnboardingRejected,
    ProvisioningUnavailable,
    demo_suffix,
)
from api.cloud_providers.byo import cluster
from api.cloud_providers.byo.transport import CONNECT_MODES, DEFAULT_CONNECT_MODE
from api.services import provisioning_messages as msg
from django.conf import settings
from shared.cloud_catalog import KUBERNETES
from shared.k8s.endpoint import UnsafeEndpoint, parse_server, pin

_DNS_LABEL = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")
_DNS_SUBDOMAIN = re.compile(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?")
_REGISTRY = re.compile(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:\d{1,5})?(/[a-z0-9._-]+)+")
_RESERVED_NAMESPACES = ("default", "kube-system", "kube-public", "kube-node-lease")
EXPOSURES = ("ingress", "nodeport", "loadbalancer")
_NODE_ADDRESS = re.compile(r"[a-z0-9]([a-z0-9.:-]{0,251}[a-z0-9])?", re.IGNORECASE)


def _check_registry_host(registry) -> None:
    """The platform builder pushes to this host, so it must not be an internal address. A name
    Launchpad cannot resolve is left to fail at push time."""
    from shared.k8s.endpoint import allow_private_endpoints, check_address, resolve

    host, _, port = registry.split("/", 1)[0].partition(":")
    allow_private = allow_private_endpoints()
    try:
        if host == "localhost":
            check_address("127.0.0.1", allow_private=allow_private)
        resolve(host, int(port or 443), allow_private=allow_private)
    except UnsafeEndpoint as e:
        if "does not resolve" in str(e):
            return
        raise IdentityError(f"identity.registry: {e}") from None


DISCOVERY_NAMESPACE = "namespace"
DISCOVERY_CLUSTER = "cluster"


def _discovery_scope(flag) -> str:
    """What the script said it granted: the optional cluster-wide read-only ClusterRole, or the
    namespace only. A hint for the dashboard; the discovery port still probes before every read."""
    if flag in (None, "", False, 0, "false", "0"):
        return DISCOVERY_NAMESPACE
    if flag in (True, 1, "true", "1"):
        return DISCOVERY_CLUSTER
    raise IdentityError("identity.discovery must be true or false")


def _dns_label(value, field):
    if not isinstance(value, str) or not _DNS_LABEL.fullmatch(value):
        raise IdentityError(f"identity.{field} must be a DNS label")
    return value


class ByoKubernetesAdapter(IdentityCallbackAdapter):
    """A Kubernetes cluster the customer already runs: no Terraform, no cloud account.

    Onboarding stores the API server, its CA and the namespace in provider_identity, and the
    ServiceAccount token (plus an optional registry push credential) sealed in
    provider_credential. "Provisioning" is a connection check; deploys go through the generic
    Kubernetes target with access brokered from here.
    """

    provider_id = "byo"
    policy_module_path = "api.cloud_providers.byo.policy_data"
    # GA, but Launchpad reaches a cluster it did not create: real clusters stay an operator decision.
    requires_operator_opt_in = True
    # Reconnect in place: Show setup command works after onboarding; the callback re-seals the
    # token and replaces the identity, pinned to the same cluster (see check_binding).
    reconnectable = True

    def enabled(self) -> bool:
        """Real (non-demo) clusters are opt-in: `byo` in REAL_PROVISIONING_PROVIDERS on both Django services."""
        return self.provider_id in settings.REAL_PROVISIONING_PROVIDERS

    def real_path_configured(self) -> bool:
        return True

    def normalize_code(self, raw) -> str:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("A cluster name is required in the 'code' field for your Kubernetes cluster.")
        value = raw.strip().lower()
        if not _DNS_LABEL.fullmatch(value):
            raise ValueError("The cluster name must be a DNS label: lowercase letters, digits and '-', at most 63.")
        return value

    def resolve_region(self, region, metadata):
        if region not in (None, ""):
            raise ValueError("Your Kubernetes cluster has no region: leave region empty.")
        return None, metadata

    def validate_identity(self, code, identity, credentials, *, is_mock):
        connect_mode = identity.get("connect_mode") or DEFAULT_CONNECT_MODE
        if connect_mode not in CONNECT_MODES:
            raise IdentityError(f"identity.connect_mode must be one of {', '.join(CONNECT_MODES)}")
        agent_mode = connect_mode == "agent"
        server = identity.get("server")
        try:
            parse_server(server)
            # In agent mode Launchpad never dials the API server: a private address is the whole point.
            if not is_mock and not agent_mode:
                pin(server)
        except UnsafeEndpoint as e:
            raise IdentityError(f"identity.server: {e}") from None
        namespace = _dns_label(identity.get("namespace"), "namespace")
        if namespace in _RESERVED_NAMESPACES or namespace.startswith("kube-"):
            raise IdentityError("identity.namespace must be a namespace of its own")
        public = {
            "server": server.strip().rstrip("/"),
            "namespace": namespace,
            "service_account": _dns_label(identity.get("service_account"), "service_account"),
        }
        ingress_class = identity.get("ingress_class")
        if not isinstance(ingress_class, str) or not _DNS_SUBDOMAIN.fullmatch(ingress_class):
            raise IdentityError("identity.ingress_class must be an IngressClass name")
        public["ingress_class"] = ingress_class
        exposure = identity.get("exposure") or "ingress"
        if exposure not in EXPOSURES:
            raise IdentityError(f"identity.exposure must be one of {', '.join(EXPOSURES)}")
        public["exposure"] = exposure
        base_domain = identity.get("base_domain")
        if base_domain not in (None, ""):
            lowered = base_domain.lower() if isinstance(base_domain, str) else ""
            if exposure != "ingress" or not _DNS_SUBDOMAIN.fullmatch(lowered):
                raise IdentityError("identity.base_domain must be a DNS name, with exposure ingress")
            public["base_domain"] = lowered
        node_address = identity.get("node_address")
        if node_address not in (None, ""):
            if not isinstance(node_address, str) or not _NODE_ADDRESS.fullmatch(node_address):
                raise IdentityError("identity.node_address must be an IP address or DNS name")
            public["node_address"] = node_address.lower()
        elif exposure == "nodeport":
            raise IdentityError("identity.node_address is required with exposure nodeport")
        if identity.get("ingress_namespace") not in (None, ""):
            public["ingress_namespace"] = _dns_label(identity["ingress_namespace"], "ingress_namespace")
        try:
            public["cluster_uid"] = str(uuid.UUID(str(identity.get("cluster_uid"))))
        except (ValueError, TypeError):
            raise IdentityError("identity.cluster_uid must be the kube-system namespace UID") from None
        public["discovery_scope"] = _discovery_scope(identity.get("discovery"))
        registry = identity.get("registry")
        if registry not in (None, ""):
            if not isinstance(registry, str) or len(registry) > 255 or not _REGISTRY.fullmatch(registry):
                raise IdentityError("identity.registry must look like registry.example.com/org/path")
            if not is_mock:
                _check_registry_host(registry)
            public["registry"] = registry
            insecure = identity.get("registry_insecure", False)
            if insecure not in (True, False, None, "true", "false", "1", "0", 1, 0):
                raise IdentityError("identity.registry_insecure must be true or false")
            public["registry_insecure"] = insecure in (True, "true", "1", 1)

        credentials = credentials if isinstance(credentials, dict) else {}
        public["connect_mode"] = connect_mode
        if is_mock and not credentials.get("token"):
            if identity.get("ca_data"):
                public["ca_data"] = cluster.normalize_ca(identity["ca_data"])
            return public, None
        if agent_mode:
            # No ServiceAccount token leaves the cluster. The agent's own material is issued in
            # complete_onboarding; the registry push credential still travels sealed when given.
            if credentials.get("token"):
                raise IdentityError("credentials.token must be absent in agent mode: the token stays in your cluster")
            if identity.get("ca_data"):
                public["ca_data"] = cluster.normalize_ca(identity["ca_data"])
            secret = {}
            if "registry" in public:
                secret["registry_username"] = cluster.validate_registry_secret(
                    credentials.get("registry_username"), "registry_username")
                secret["registry_password"] = cluster.validate_registry_secret(
                    credentials.get("registry_password"), "registry_password")
            return public, json.dumps(secret, sort_keys=True)
        public["ca_data"] = cluster.normalize_ca(identity.get("ca_data"))
        secret = {"token": cluster.validate_token(credentials.get("token"))}
        if "registry" in public:
            secret["registry_username"] = cluster.validate_registry_secret(
                credentials.get("registry_username"), "registry_username")
            secret["registry_password"] = cluster.validate_registry_secret(
                credentials.get("registry_password"), "registry_password")
        return public, json.dumps(secret, sort_keys=True)

    def check_binding(self, infra, public) -> None:
        """A reconnect must come from the cluster this infrastructure already points at: the
        kube-system namespace UID is the cluster's identity. A rebuilt cluster is a new infrastructure
        (its apps and policies are gone with the old one)."""
        current = (infra.provider_identity or {}).get("cluster_uid")
        if infra.is_cloud_authenticated and current and current != public.get("cluster_uid"):
            raise OnboardingRejected(409, {
                "error": "This infrastructure is connected to a different cluster (the kube-system "
                         "namespace UID differs). Run the connect command on that cluster, or create a new "
                         "infrastructure for this one.",
            })

    def apply_policy_refresh(self, infra, data) -> None:
        """A refresh run reports whether the cluster-wide discovery ClusterRole is in place now."""
        from api.models.infrastructure import Infrastructure

        if "discovery" not in data:
            return
        try:
            scope = _discovery_scope(data.get("discovery"))
        except IdentityError as e:
            raise OnboardingRejected(400, {"error": str(e).replace("identity.", "")}) from None
        identity = dict(infra.provider_identity or {})
        if identity.get("discovery_scope") == scope:
            return
        identity["discovery_scope"] = scope
        Infrastructure.objects.filter(id=infra.id).update(provider_identity=identity)
        infra.provider_identity = identity

    def discovery_port(self):
        from api.cloud_providers.byo.discovery import ByoDiscovery

        return ByoDiscovery(self)

    def discovery_credentials(self, infra) -> dict:
        """The port reaches the cluster through byo/transport.py, which opens the sealed token itself;
        nothing is handed through the service."""
        return {}

    def discovery_scope(self, infra) -> str:
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        return identity.get("discovery_scope") or DISCOVERY_NAMESPACE

    def complete_onboarding(self, data, infra) -> dict:
        from api.cloud_providers.byo import agent

        result = super().complete_onboarding(data, infra)
        if not agent.is_agent_mode(infra) or infra.is_mock:
            return result
        # Agent mode: mint the agent token and signing key now, return the token and the install
        # data once (the script writes them into the cluster); persist only the hash and the public key.
        return {**result, "agent": agent.rotate(infra, image=agent.setting("BYO_AGENT_IMAGE"),
                                                 rules={"namespace_rules": self.policy_module().rules(),
                                                        "cluster_rules": self.agent_cluster_rules(infra)})}

    def refresh_response_extras(self, infra, data) -> dict:
        """A refresh run with rotate_agent_token re-keys the agent: a new token (hash kept) and signing
        key, returned once for the script to install; the old token stops working at once."""
        from api.cloud_providers.byo import agent

        if not data.get("rotate_agent_token") or not agent.is_agent_mode(infra) or infra.is_mock:
            return {}
        return {"agent": agent.rotate(infra, image=agent.setting("BYO_AGENT_IMAGE"),
                                      rules={"namespace_rules": self.policy_module().rules(),
                                             "cluster_rules": self.agent_cluster_rules(infra)})}

    def agent_cluster_rules(self, infra) -> list:
        """Cluster-wide reads the agent may forward: the discovery ClusterRole's rules, and only when
        the script granted it (--discovery); nothing otherwise."""
        if self.discovery_scope(infra) != DISCOVERY_CLUSTER:
            return []
        rules = getattr(self.policy_module(), "discovery_rules", None)
        return list(rules()) if callable(rules) else []

    def provisions_for_real(self, compute_type) -> bool:
        return self.enabled()

    def provisioner_for(self, compute_type):
        from api.services.cluster_attach_provisioner import ClusterAttachProvisioner

        return ClusterAttachProvisioner(self)

    def brokers_runtime(self, compute_type) -> bool:
        return True

    def runtime_operation_kinds(self, operation) -> tuple:
        return (KUBERNETES,) if operation == "registry_login" else ()

    def run_runtime_operation(self, infra, environment, operation, params):
        from api.cloud_providers.runtime_operations import RuntimeOperationError

        if operation != "registry_login":
            raise RuntimeOperationError(f"{self.label} has no runtime operation {operation!r}")
        return cluster.registry_login(infra)

    def cluster_access(self, infra, environment) -> dict:
        from api.cloud_providers.byo import agent

        if agent.is_agent_mode(infra):
            raise ProvisioningUnavailable(msg.BYO_AGENT_MODE_NO_DIRECT_ACCESS)
        return cluster.access(infra)

    @contextmanager
    def cluster_ops(self, infra):
        """The ClusterOps teardown uses (byo/ops.py), over whichever transport the infrastructure's
        connect mode selects (byo/transport.py): direct API access or the in-cluster agent."""
        from api.cloud_providers.byo.ops import ClusterOps
        from api.cloud_providers.byo.transport import transport_for

        with transport_for(infra) as transport:
            yield ClusterOps(transport, infra.provider_identity["namespace"])

    def customer_verify_context(self, infra) -> dict | None:
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        return {"namespace": identity.get("namespace") or "launchpad"}

    def customer_verify_command(self, infra_id, context, report_url, token) -> str | None:
        return (
            f"LAUNCHPAD_INFRA_ID={shlex.quote(str(infra_id))} "
            f"LAUNCHPAD_NAMESPACE={shlex.quote(context.get('namespace') or 'launchpad')} "
            f"LAUNCHPAD_REPORT_TOKEN={shlex.quote(token)} "
            f"bash delete_k8s_service_account.sh --report-to {shlex.quote(report_url)}"
        )

    def teardown(self, infra):
        if self.teardown_is_simulated(infra):
            return super().teardown(infra)
        from api.cloud_providers.byo.teardown import ByoTeardown

        return ByoTeardown(self)

    def demo_teardown_resources(self, infra) -> list:
        from api.cloud_providers.teardown import Resource

        identity = getattr(infra, "provider_identity", None)
        namespace = (identity if isinstance(identity, dict) else {}).get("namespace") or "launchpad"
        return [
            Resource(kind="byo:namespace-contents", id=f"{namespace}/*", name=f"apps in {namespace}",
                     location=namespace, billable=False, owner="terraform"),
            Resource(kind="byo:serviceaccount", id=f"{namespace}/serviceaccounts/launchpad-deployer",
                     name="launchpad-deployer", location=namespace, billable=False, owner="access"),
        ]

    def probe_cluster(self, infra):
        return cluster.probe(infra, self.policy_module())

    def attached_environment_outputs(self, infra) -> dict:
        identity = infra.provider_identity or {}
        return {
            "vpc_id": None,
            "cluster_arn": identity.get("server"),
            "alb_dns": None,
            "ecr_repository_url": identity.get("registry"),
        }

    def access_scope(self, infra) -> tuple:
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        return (identity.get("cluster_uid") or infra.code, identity.get("namespace") or "launchpad")

    def terraform_scope(self, infra) -> str:
        raise ValueError(f"{self.label} has no Terraform: Launchpad creates nothing outside your namespace")

    def demo_names(self, infra, region, compute_type):
        name = infra.code or f"cluster-{demo_suffix(infra.id)}"
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        return {
            "name": name,
            "network": None,
            "cluster": identity.get("server") or f"https://{name}.k8s.mock.invalid",
            "registry": identity.get("registry") or f"registry.mock.invalid/{name}",
            "endpoint": f"{name}-{demo_suffix(infra.id, 6)}.ingress.mock.invalid",
            "namespace": identity.get("namespace") or "launchpad",
        }

    def demo_provision_stages(self, infra, region, outputs, databases) -> list:
        names = self.demo_names(infra, region, infra.compute_type)
        return [
            f"[MOCK] demo mode: simulating {self.label} {names['name']}; nothing is created in your cluster",
            *self.demo_stage_lines(infra, region, names),
            f"[MOCK] endpoint {names['endpoint']}",
            "[MOCK] environment ACTIVE",
        ]

    def demo_database_host(self, db, region, account_id, suffix):
        raise ValueError(f"{self.label} offers no managed databases")

    def demo_secret_ref(self, db, region, account_id, suffix):
        raise ValueError(f"{self.label} offers no managed databases")

    def demo_stage_lines(self, infra, region, names):
        return [
            f"[MOCK] connecting to {names['cluster']} with the launchpad-deployer ServiceAccount token",
            f"[MOCK] checking the launchpad-deployer Role in namespace {names['namespace']}",
            "[MOCK] nothing to create: your cluster, ingress controller and registry already exist",
        ]
