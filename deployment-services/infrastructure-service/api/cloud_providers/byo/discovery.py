"""BYO Kubernetes DiscoveryPort: what runs in a cluster the customer connected, read only.

Honest about scope. The launchpad-deployer token sees its own namespace (the Role's get/list
verbs cover workloads, services, ingresses, volume claims and pods), and nothing else unless
the customer ran create_k8s_service_account.sh --discovery, which adds the launchpad-discovery
ClusterRole (nodes, namespaces, workloads, services, ingresses, volumes, storage classes; get
and list only). The port does not trust provider_identity.discovery_scope: every cluster-wide
read is simply attempted and a 403 becomes a SectionAccess(denied) naming the grant.

Transport. Every read is one `GET path` through a ClusterReader built on
api.cloud_providers.byo.transport (direct dial with the pinned, TLS-verified, no-redirect
client, or the in-cluster agent's command channel); the port never touches a socket itself.

No secrets. Workload specs carry environment variables and the last-applied annotation
embeds the whole manifest; normalizers copy names, images, replica counts and status only.
Secrets and ConfigMaps are never requested, and the Role cannot read them anyway.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from api.cloud_providers import discovery as d
from api.cloud_providers import rest_discovery as rd
from api.cloud_providers.byo import policy_data

HERE = str(Path(__file__).resolve().parent)
INFRA_LABEL = "launchpad.dev/infra"
MANAGED_LABELS = ("launchpad.dev/managed", "app.kubernetes.io/managed-by")
APP_LABEL = "launchpad.dev/app"
CLUSTER_ROLE_GRANT = "ClusterRole launchpad-discovery (create_k8s_service_account.sh --discovery)"
NAMESPACE_ROLE_GRANT = "Role launchpad-deployer"
LABELS = {
    d.KUBERNETES: "Cluster, nodes and namespaces",
    d.CONTAINERS: "Workloads",
    d.DATABASES: "Databases",
    d.LOAD_BALANCERS: "Services and ingresses",
}
WORKLOADS = (("deployments", "k8s:deployment"), ("statefulsets", "k8s:statefulset"), ("daemonsets", "k8s:daemonset"))
DISCOVERED_NAMESPACE_RESOURCES = ("deployments", "statefulsets", "daemonsets", "services", "ingresses", "persistentvolumeclaims")
CLUSTER_WIDE = "[cluster-wide]"
# Cluster-wide, only the Services that expose something outside the cluster are worth a row.
EXPOSED_SERVICE_TYPES = ("LoadBalancer", "NodePort")


def action(verb: str, group: str, resource: str, *, cluster_wide: bool = False) -> str:
    base = f"{verb} {group or 'core'}/{resource}"
    return f"{base} {CLUSTER_WIDE}" if cluster_wide else base


NODES_ACTION = action("list", "", "nodes", cluster_wide=True)
NAMESPACES_ACTION = action("list", "", "namespaces", cluster_wide=True)


class ReadDenied(rd.ReadDenied):
    pass


class ReadFailed(rd.ReadFailed):
    pass


class ClusterReader:
    """One GET of a Kubernetes API path. The only thing the port needs from a transport."""

    def __init__(self, transport, scope: d.DiscoveryScope):
        self.transport = transport
        self.scope = scope

    def get(self, path: str, params: dict | None = None) -> dict:
        if self.scope.expired():
            raise rd.ReadTimeout("discovery time budget exhausted")
        status, body = self.transport.request("GET", path, params)
        if status in (401, 403):
            raise ReadDenied(f"HTTP {status}")
        if status == 404:
            raise rd.ReadUnsupported(f"HTTP {status}")
        if status >= 300:
            raise ReadFailed(f"GET {path} failed with HTTP {status}")
        return body if isinstance(body, dict) else {}

    def items(self, path: str, limit: int):
        """Items across `continue` pages, at most `limit` of them."""
        params = {"limit": str(min(limit, 500))}
        seen = 0
        while True:
            page = self.get(path, params)
            for item in page.get("items") or []:
                yield item
                seen += 1
                if seen >= limit:
                    return
            token = (page.get("metadata") or {}).get("continue")
            if not token:
                return
            params = {**params, "continue": token}


def reader_for(infra, scope: d.DiscoveryScope) -> ClusterReader:
    from api.cloud_providers.byo.transport import transport_for

    return ClusterReader(transport_for(infra), scope)


def _meta(obj: dict) -> dict:
    return obj.get("metadata") if isinstance(obj.get("metadata"), dict) else {}


def _managed(obj: dict) -> tuple[bool, str | None]:
    return rd.managed_by(_meta(obj).get("labels"), infra_key=INFRA_LABEL, managed_keys=MANAGED_LABELS)


def _images(spec: dict) -> list[str]:
    template = (spec.get("template") or {}).get("spec") or {}
    return [str(c.get("image")) for c in template.get("containers") or [] if c.get("image")]


def _created(obj: dict) -> str | None:
    return rd.iso(_meta(obj).get("creationTimestamp"))


def _node_ready(node: dict) -> bool:
    for condition in (node.get("status") or {}).get("conditions") or []:
        if condition.get("type") == "Ready":
            return condition.get("status") == "True"
    return False


class ByoDiscovery(d.DiscoveryPort):
    provider_id = "byo"

    def __init__(self, adapter, *, reader_factory=None):
        self.adapter = adapter
        self._reader_factory = reader_factory or reader_for

    def section_labels(self) -> dict:
        return dict(LABELS)

    def required_actions(self) -> tuple:
        """Kubernetes verbs as "<verb> <group>/<resource>" (core group spelled core); the cluster-wide
        ones need the optional ClusterRole and say so."""
        namespace = tuple(action(verb, rule["apiGroups"][0], resource) for rule in policy_data.rules()
                          for resource in rule["resources"] for verb in rule["verbs"]
                          if verb == "list" and resource in DISCOVERED_NAMESPACE_RESOURCES)
        cluster = tuple(action(verb, rule["apiGroups"][0], resource, cluster_wide=True)
                        for rule in policy_data.discovery_rules() for resource in rule["resources"]
                        for verb in rule["verbs"] if verb == "list")
        return tuple(dict.fromkeys(namespace + cluster))

    def actions_for(self, category) -> tuple:
        if category == d.KUBERNETES:
            return (NODES_ACTION, NAMESPACES_ACTION)
        if category == d.CONTAINERS:
            return (action("list", "apps", "deployments"), action("list", "apps", "statefulsets"),
                    action("list", "apps", "daemonsets"), action("list", "apps", "deployments", cluster_wide=True))
        if category == d.LOAD_BALANCERS:
            return (action("list", "", "services"), action("list", "networking.k8s.io", "ingresses"),
                    action("list", "", "services", cluster_wide=True),
                    action("list", "networking.k8s.io", "ingresses", cluster_wide=True))
        return ()

    # ── real path ──────────────────────────────────────────────────────────────

    def discover(self, infra, credentials: dict, scope: d.DiscoveryScope) -> d.Inventory:
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        namespace = str(identity.get("namespace") or "")
        if not namespace:
            raise d.DiscoveryUnavailable("This cluster has no Launchpad namespace recorded yet")
        from api.cloud_providers.adapters.base import ProvisioningUnavailable

        account = str(infra.code or "")
        sections = []
        try:
            reader = self._reader_factory(infra, scope)
            with_transport = getattr(reader.transport, "__enter__", None)
            context = reader.transport if with_transport else _NoContext()
            with context:
                readers = {
                    d.KUBERNETES: self._cluster,
                    d.CONTAINERS: self._workloads,
                    d.DATABASES: self._databases,
                    d.LOAD_BALANCERS: self._traffic,
                }
                for category in scope.categories:
                    if category not in readers:
                        continue
                    collector = rd.Collector(category, LABELS[category], scope)
                    readers[category](reader, namespace, account, collector)
                    sections.append(collector.section())
        except ProvisioningUnavailable as e:
            # The transport's messages are the fixed, customer-safe ones (no token, CA or body).
            raise d.DiscoveryUnavailable(str(e)) from None
        return d.build_inventory(self.provider_id, account, scope, sections, labels=LABELS)

    def _cluster(self, reader, namespace, account, out):
        version = None

        def read_version():
            nonlocal version
            version = reader.get("/version").get("gitVersion")
        out.read(read_version, actions=())

        nodes = []
        def read_nodes():
            nodes.extend(reader.items("/api/v1/nodes", out.scope.max_items_per_section + 1))
        out.read(read_nodes, actions=(NODES_ACTION,))
        node_access = out.access[-1]

        info = (nodes[0].get("status") or {}).get("nodeInfo") or {} if nodes else {}
        ready = sum(1 for n in nodes if _node_ready(n))
        out.add(d.InventoryItem(
            id=f"cluster/{account}", kind="k8s:cluster", category=d.KUBERNETES, name=account, status="reachable",
            version=version, access=d.ITEM_ACCESS_FULL if node_access.status == d.ACCESS_OK else d.ITEM_ACCESS_LIMITED,
            counts={"nodes": len(nodes), "nodes_ready": ready} if node_access.status == d.ACCESS_OK else {},
            attributes={k: v for k, v in {"namespace": namespace, "runtime": info.get("containerRuntimeVersion"),
                                          "os": info.get("osImage")}.items() if v},
        ))

        def read_namespaces():
            for ns in reader.items("/api/v1/namespaces", out.scope.max_items_per_section + 1):
                managed, infra_id = _managed(ns)
                name = str(_meta(ns).get("name") or "")
                if not out.add(d.InventoryItem(
                    id=f"namespace/{name}", kind="k8s:namespace", category=d.KUBERNETES, name=name,
                    status=(ns.get("status") or {}).get("phase"), created_at=_created(ns),
                    launchpad_managed=managed or name == namespace, launchpad_infra_id=infra_id,
                    attributes={"own": "true"} if name == namespace else {},
                )):
                    return
        out.read(read_namespaces, actions=(NAMESPACES_ACTION,))

    def _workloads(self, reader, namespace, account, out):
        def item(obj, kind, scope_note):
            meta = _meta(obj)
            spec = obj.get("spec") or {}
            status = obj.get("status") or {}
            managed, infra_id = _managed(obj)
            desired = int(spec.get("replicas") if spec.get("replicas") is not None else status.get("desiredNumberScheduled") or 0)
            ready = int(status.get("readyReplicas") or status.get("numberReady") or 0)
            return d.InventoryItem(
                id=f"{meta.get('namespace')}/{kind.split(':')[1]}/{meta.get('name')}", kind=kind, category=d.CONTAINERS,
                name=str(meta.get("name") or ""), status="ready" if desired and ready >= desired else ("degraded" if desired else "scaled to zero"),
                created_at=_created(obj), launchpad_managed=managed, launchpad_infra_id=infra_id,
                counts={"replicas": desired, "ready": ready},
                attributes={k: v for k, v in {"namespace": str(meta.get("namespace") or ""), "images": ", ".join(_images(spec)) or None,
                                              "scope": scope_note, "app": (meta.get("labels") or {}).get(APP_LABEL)}.items() if v},
            )

        for resource, kind in WORKLOADS:
            def read_own(resource=resource, kind=kind):
                for obj in reader.items(f"/apis/apps/v1/namespaces/{namespace}/{resource}", out.scope.max_items_per_section + 1):
                    if not out.add(item(obj, kind, "own namespace")):
                        return
            out.read(read_own, region=namespace, actions=(action("list", "apps", resource),))

        def read_cluster_wide():
            for obj in reader.items("/apis/apps/v1/deployments", out.scope.max_items_per_section + 1):
                if str(_meta(obj).get("namespace")) == namespace:
                    continue
                if not out.add(item(obj, "k8s:deployment", "other namespace")):
                    return
        out.read(read_cluster_wide, actions=(action("list", "apps", "deployments", cluster_wide=True),))
        if out.access[-1].status == d.ACCESS_DENIED:
            out.access[-1] = d.SectionAccess(
                category=d.CONTAINERS, status=d.ACCESS_DENIED, actions=out.access[-1].actions,
                message=f"Only Launchpad's namespace is visible; the rest of the cluster needs {CLUSTER_ROLE_GRANT}.")

    def _databases(self, reader, namespace, account, out):
        out.access.append(d.SectionAccess(
            category=d.DATABASES, status=d.ACCESS_UNSUPPORTED,
            message="A cluster you bring has no managed database service; databases running as StatefulSets appear under Workloads.",
        ))

    def _traffic(self, reader, namespace, account, out):
        def service_item(svc, scope_note):
            meta, spec, status = _meta(svc), svc.get("spec") or {}, svc.get("status") or {}
            ingress = ((status.get("loadBalancer") or {}).get("ingress") or [{}])[0]
            managed, infra_id = _managed(svc)
            return d.InventoryItem(
                id=f"{meta.get('namespace')}/service/{meta.get('name')}", kind="k8s:service", category=d.LOAD_BALANCERS,
                name=str(meta.get("name") or ""), created_at=_created(svc), launchpad_managed=managed, launchpad_infra_id=infra_id,
                counts={"ports": len(spec.get("ports") or [])},
                attributes={k: v for k, v in {"namespace": str(meta.get("namespace") or ""), "lb_type": "service",
                                              "type": spec.get("type"), "address": ingress.get("hostname") or ingress.get("ip"),
                                              "scope": scope_note}.items() if v},
            )

        def ingress_item(ing, scope_note):
            meta, spec, status = _meta(ing), ing.get("spec") or {}, ing.get("status") or {}
            lb = ((status.get("loadBalancer") or {}).get("ingress") or [{}])[0]
            managed, infra_id = _managed(ing)
            hosts = [r.get("host") for r in spec.get("rules") or [] if r.get("host")]
            return d.InventoryItem(
                id=f"{meta.get('namespace')}/ingress/{meta.get('name')}", kind="k8s:ingress", category=d.LOAD_BALANCERS,
                name=str(meta.get("name") or ""), created_at=_created(ing), launchpad_managed=managed, launchpad_infra_id=infra_id,
                counts={"rules": len(spec.get("rules") or []), "tls_hosts": sum(len(t.get("hosts") or []) for t in spec.get("tls") or [])},
                attributes={k: v for k, v in {"namespace": str(meta.get("namespace") or ""), "lb_type": "ingress",
                                              "class": spec.get("ingressClassName"), "hosts": ", ".join(hosts) or None,
                                              "address": lb.get("hostname") or lb.get("ip"), "scope": scope_note}.items() if v},
            )

        def read_own_services():
            for svc in reader.items(f"/api/v1/namespaces/{namespace}/services", out.scope.max_items_per_section + 1):
                if not out.add(service_item(svc, "own namespace")):
                    return
        out.read(read_own_services, region=namespace, actions=(action("list", "", "services"),))

        def read_own_ingresses():
            for ing in reader.items(f"/apis/networking.k8s.io/v1/namespaces/{namespace}/ingresses", out.scope.max_items_per_section + 1):
                if not out.add(ingress_item(ing, "own namespace")):
                    return
        out.read(read_own_ingresses, region=namespace, actions=(action("list", "networking.k8s.io", "ingresses"),))

        def read_cluster_services():
            for svc in reader.items("/api/v1/services", out.scope.max_items_per_section + 1):
                if str(_meta(svc).get("namespace")) == namespace or (svc.get("spec") or {}).get("type") not in EXPOSED_SERVICE_TYPES:
                    continue
                if not out.add(service_item(svc, "other namespace")):
                    return
        out.read(read_cluster_services, actions=(action("list", "", "services", cluster_wide=True),))

        def read_cluster_ingresses():
            for ing in reader.items("/apis/networking.k8s.io/v1/ingresses", out.scope.max_items_per_section + 1):
                if str(_meta(ing).get("namespace")) == namespace:
                    continue
                if not out.add(ingress_item(ing, "other namespace")):
                    return
        out.read(read_cluster_ingresses, actions=(action("list", "networking.k8s.io", "ingresses", cluster_wide=True),))
        for index, access in enumerate(out.access):
            if access.status == d.ACCESS_DENIED and access.region is None:
                out.access[index] = d.SectionAccess(
                    category=d.LOAD_BALANCERS, status=d.ACCESS_DENIED, actions=access.actions,
                    message=f"Only Launchpad's namespace is visible; the rest of the cluster needs {CLUSTER_ROLE_GRANT}.")

    # ── demo ───────────────────────────────────────────────────────────────────

    def demo_inventory(self, infra, scope: d.DiscoveryScope) -> d.Inventory:
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        namespace = str(identity.get("namespace") or "launchpad")
        cluster_wide = identity.get("discovery_scope") == "cluster"
        account = str(infra.code or "cluster")
        infra_id = str(infra.id)
        digest = hashlib.sha256(f"byo-discovery:{infra.id}".encode()).hexdigest()
        team = ["payments", "search", "analytics", "mobile-api"][int(digest[:2], 16) % 4]
        year = 2023 + int(digest[2:4], 16) % 3
        nodes = 3 + int(digest[4:5], 16) % 5
        denied = (lambda cat, actions: d.SectionAccess(
            category=cat, status=d.ACCESS_DENIED, actions=actions,
            message=f"Only Launchpad's namespace is visible; the rest of the cluster needs {CLUSTER_ROLE_GRANT}."))
        sections = []
        if d.KUBERNETES in scope.categories:
            items = [d.InventoryItem(
                id=f"cluster/{account}", kind="k8s:cluster", category=d.KUBERNETES, name=account, status="reachable",
                version="v1.31.2", access=d.ITEM_ACCESS_FULL if cluster_wide else d.ITEM_ACCESS_LIMITED,
                counts={"nodes": nodes, "nodes_ready": nodes} if cluster_wide else {},
                attributes={"namespace": namespace, **({"runtime": "containerd://1.7.22", "os": "Ubuntu 22.04.5 LTS"} if cluster_wide else {})},
            )]
            access = [rd.ok(d.KUBERNETES)]
            if cluster_wide:
                items += [d.InventoryItem(id=f"namespace/{name}", kind="k8s:namespace", category=d.KUBERNETES, name=name, status="Active",
                                          created_at=f"{year}-0{1 + int(digest[5:6], 16) % 9}-10T08:00:00+00:00",
                                          launchpad_managed=name == namespace, launchpad_infra_id=infra_id if name == namespace else None,
                                          attributes={"own": "true"} if name == namespace else {})
                          for name in (namespace, team, "monitoring", "ingress-nginx")]
                access += [rd.ok(d.KUBERNETES), rd.ok(d.KUBERNETES)]
            else:
                access += [denied(d.KUBERNETES, (NODES_ACTION,)), denied(d.KUBERNETES, (NAMESPACES_ACTION,))]
            sections.append(d.Section(d.KUBERNETES, LABELS[d.KUBERNETES], tuple(items), tuple(access)))
        if d.CONTAINERS in scope.categories:
            items = [d.InventoryItem(
                id=f"{namespace}/deployment/web", kind="k8s:deployment", category=d.CONTAINERS, name="web", status="ready",
                created_at=f"{year}-12-01T12:00:00+00:00", launchpad_managed=True, launchpad_infra_id=infra_id,
                counts={"replicas": 2, "ready": 2},
                attributes={"namespace": namespace, "images": f"registry.mock.invalid/{account}/web:{digest[6:13]}", "scope": "own namespace", "app": "web"},
            )]
            access = [rd.ok(d.CONTAINERS, region=namespace) for _ in WORKLOADS]
            if cluster_wide:
                items += [d.InventoryItem(
                    id=f"{team}/deployment/{team}-{svc}", kind="k8s:deployment", category=d.CONTAINERS, name=f"{team}-{svc}", status="ready",
                    created_at=f"{year}-0{1 + n}-15T09:30:00+00:00", counts={"replicas": n + 1, "ready": n + 1},
                    attributes={"namespace": team, "images": f"ghcr.io/acme/{team}-{svc}:1.{n}.0", "scope": "other namespace"},
                ) for n, svc in enumerate(("api", "worker"), start=1)]
                access.append(rd.ok(d.CONTAINERS))
            else:
                access.append(denied(d.CONTAINERS, (action("list", "apps", "deployments", cluster_wide=True),)))
            sections.append(d.Section(d.CONTAINERS, LABELS[d.CONTAINERS], tuple(items), tuple(access)))
        if d.DATABASES in scope.categories:
            sections.append(d.Section(d.DATABASES, LABELS[d.DATABASES], (), (d.SectionAccess(
                category=d.DATABASES, status=d.ACCESS_UNSUPPORTED,
                message="A cluster you bring has no managed database service; databases running as StatefulSets appear under Workloads."),)))
        if d.LOAD_BALANCERS in scope.categories:
            ingress_class = str(identity.get("ingress_class") or "nginx")
            items = [
                d.InventoryItem(id=f"{namespace}/service/web", kind="k8s:service", category=d.LOAD_BALANCERS, name="web",
                                launchpad_managed=True, launchpad_infra_id=infra_id, counts={"ports": 1},
                                attributes={"namespace": namespace, "lb_type": "service", "type": "ClusterIP", "scope": "own namespace"}),
                d.InventoryItem(id=f"{namespace}/ingress/web", kind="k8s:ingress", category=d.LOAD_BALANCERS, name="web",
                                launchpad_managed=True, launchpad_infra_id=infra_id, counts={"rules": 1, "tls_hosts": 0},
                                attributes={"namespace": namespace, "lb_type": "ingress", "class": ingress_class,
                                            "address": f"{account}-{digest[13:19]}.ingress.mock.invalid", "scope": "own namespace"}),
            ]
            access = [rd.ok(d.LOAD_BALANCERS, region=namespace), rd.ok(d.LOAD_BALANCERS, region=namespace)]
            if cluster_wide:
                items.append(d.InventoryItem(
                    id="ingress-nginx/service/ingress-nginx-controller", kind="k8s:service", category=d.LOAD_BALANCERS,
                    name="ingress-nginx-controller", counts={"ports": 2},
                    attributes={"namespace": "ingress-nginx", "lb_type": "service", "type": "LoadBalancer",
                                "address": f"{int(digest[20:22], 16)}.{int(digest[22:24], 16)}.{int(digest[24:26], 16)}.{int(digest[26:28], 16)}",
                                "scope": "other namespace"}))
                access += [rd.ok(d.LOAD_BALANCERS), rd.ok(d.LOAD_BALANCERS)]
            else:
                access += [denied(d.LOAD_BALANCERS, (action("list", "", "services", cluster_wide=True),)),
                           denied(d.LOAD_BALANCERS, (action("list", "networking.k8s.io", "ingresses", cluster_wide=True),))]
            sections.append(d.Section(d.LOAD_BALANCERS, LABELS[d.LOAD_BALANCERS], tuple(items), tuple(access)))
        return d.build_inventory(self.provider_id, account, scope, sections, labels=LABELS, simulated=True)


class _NoContext:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False
