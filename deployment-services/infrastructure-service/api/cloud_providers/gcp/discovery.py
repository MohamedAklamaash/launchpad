"""GCP DiscoveryPort: what already exists in the connected project, read only.

GKE clusters, Cloud Run services, Cloud SQL and Memorystore instances and load-balancer forwarding
rules, through the list calls policy.json declares under "discovery" (the deployer holds
roles/container.clusterViewer and roles/run.viewer for the first two since v7). Every call is a GET
with the deployer's short-lived token; scope.regions is the only set of regions scanned (GKE and
Cloud SQL list project-wide in one call and are filtered to those regions). Response fields that
could carry a secret (masterAuth, a service's template with its env, serverCaCert, authString) are
never copied: the normalizers below pick named fields only.

Mock-verified only: never run against a real project (real GCP runs are on hold).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from api.cloud_providers import discovery as d
from api.cloud_providers import rest_discovery as rd
from api.cloud_providers.gcp import policy_data

HERE = str(Path(__file__).resolve().parent)
CONTAINER = "https://container.googleapis.com/v1"
RUN = "https://run.googleapis.com/v2"
SQL = "https://sqladmin.googleapis.com/v1"
REDIS = "https://redis.googleapis.com/v1"
COMPUTE = "https://compute.googleapis.com/compute/v1"
CONSOLE = "https://console.cloud.google.com"
INFRA_LABEL = "launchpad-infra"
MANAGED_LABELS = ("launchpad-managed", "managed-by")

SERVICE_CATEGORY = {
    "networks": d.NETWORKS,
    "gke": d.KUBERNETES,
    "cloud_run": d.CONTAINERS,
    "cloud_sql": d.DATABASES,
    "memorystore": d.DATABASES,
    "load_balancers": d.LOAD_BALANCERS,
}
LABELS = {
    d.NETWORKS: "Networks (VPC)",
    d.KUBERNETES: "Kubernetes clusters (GKE)",
    d.CONTAINERS: "Containers (Cloud Run)",
    d.DATABASES: "Databases (Cloud SQL, Memorystore)",
    d.LOAD_BALANCERS: "Load balancers",
}


def _region_of(location: str) -> str:
    """A GKE location is a region (us-central1) or a zone (us-central1-a)."""
    parts = location.split("-")
    return "-".join(parts[:2]) if len(parts) == 3 else location


def _managed(item: dict) -> tuple[bool, str | None]:
    return rd.managed_by(item.get("labels"), infra_key=INFRA_LABEL, managed_keys=MANAGED_LABELS)


def _cost(kind: str) -> float | None:
    return rd.monthly_estimate(HERE, kind)


class GcpDiscovery(d.DiscoveryPort):
    provider_id = "gcp"

    def __init__(self, adapter, *, session=None):
        self.adapter = adapter
        self._session = session

    def section_labels(self) -> dict:
        return dict(LABELS)

    def _reads(self) -> list[dict]:
        return policy_data.discovery()["reads"]

    def required_actions(self) -> tuple:
        return tuple(f"{read['api']}/{call}" for read in self._reads() for call in read["calls"])

    def actions_for(self, category) -> tuple:
        return tuple(f"{read['api']}/{call}" for read in self._reads()
                     if SERVICE_CATEGORY[read["service"]] == category for call in read["calls"])

    # ── real path ──────────────────────────────────────────────────────────────

    def discover(self, infra, credentials: dict, scope: d.DiscoveryScope) -> d.Inventory:
        token = credentials.get("GOOGLE_OAUTH_ACCESS_TOKEN")
        if not token:
            raise d.DiscoveryUnavailable("Google Cloud discovery needs the deployer's access token")
        project = self.adapter.terraform_scope(infra)
        reader = rd.RestReader(lambda: token, scope, session=self._session)
        readers = {
            d.NETWORKS: self._networks,
            d.KUBERNETES: self._gke,
            d.CONTAINERS: self._cloud_run,
            d.DATABASES: self._databases,
            d.LOAD_BALANCERS: self._load_balancers,
        }
        sections = []
        for category in scope.categories:
            if category not in readers:
                continue
            collector = rd.Collector(category, LABELS[category], scope)
            readers[category](reader, project, scope, collector)
            sections.append(collector.section())
        return d.build_inventory(self.provider_id, project, scope, sections, labels=LABELS)

    def _networks(self, reader, project, scope, out):
        """VPC networks and firewalls are global; subnetworks, Cloud Routers (NAT) and addresses are
        regional. Every row links to its network, so the topology view works for GCP too."""
        actions = self.actions_for(d.NETWORKS)
        network_of = {}

        def network_name(url) -> str:
            return str(url or "").rsplit("/", 1)[-1]

        def read_networks():
            for network in reader.pages(f"{COMPUTE}/projects/{project}/global/networks", "items"):
                name = str(network.get("name") or "")
                network_of[str(network.get("selfLink") or "")] = name
                subnets = network.get("subnetworks") or []
                item = d.InventoryItem(
                    id=str(network.get("selfLink") or f"projects/{project}/global/networks/{name}"), kind="compute.network",
                    category=d.NETWORKS, name=name, region="global", status="active",
                    created_at=rd.iso(network.get("creationTimestamp")),
                    console_url=f"{CONSOLE}/networking/networks/details/{name}?project={project}",
                    counts={"subnets": len(subnets)},
                    attributes={k: v for k, v in {
                        "mode": "auto" if network.get("autoCreateSubnetworks") else "custom",
                        "default": "yes" if name == "default" else "no",
                        "routing": str((network.get("routingConfig") or {}).get("routingMode") or "").lower() or None,
                        "mtu": str(network["mtu"]) if network.get("mtu") else None,
                    }.items() if v},
                    flags=(d.FLAG_UNTAGGED,) if name == "default" else (),
                    est_monthly_usd=0.0, cost_note="free; Cloud NAT, addresses and egress bill",
                )
                if not out.add(item):
                    return
        out.read(read_networks, region="global", actions=actions)

        def read_firewalls():
            for rule in reader.pages(f"{COMPUTE}/projects/{project}/global/firewalls", "items"):
                name = str(rule.get("name") or "")
                network = network_name(rule.get("network"))
                direction = str(rule.get("direction") or "INGRESS").lower()
                sources = [str(r) for r in rule.get("sourceRanges") or []]
                rows = []
                for allowed in rule.get("allowed") or []:
                    protocol = str(allowed.get("IPProtocol") or "all")
                    ports = ", ".join(str(p) for p in allowed.get("ports") or []) or "all"
                    for source in sources or ["(tags or service accounts)"]:
                        rows.append({"protocol": protocol, "ports": ports, "source": source})
                world = [r for r in rows if r["source"] in ("0.0.0.0/0", "::/0")]
                flags = []
                if direction == "ingress" and world and not rule.get("disabled"):
                    web_only = all(r["protocol"] == "tcp" and r["ports"] in ("80", "443", "80, 443", "443, 80") for r in world)
                    flags.append(d.FLAG_OPEN_WEB if web_only else d.FLAG_OPEN_TO_WORLD)
                item = d.InventoryItem(
                    id=str(rule.get("selfLink") or f"projects/{project}/global/firewalls/{name}"), kind="compute.firewall",
                    category=d.NETWORKS, name=name, region="global",
                    status="disabled" if rule.get("disabled") else "open to the world" if d.FLAG_OPEN_TO_WORLD in flags else "web only" if d.FLAG_OPEN_WEB in flags else "restricted",
                    created_at=rd.iso(rule.get("creationTimestamp")),
                    console_url=f"{CONSOLE}/net-security/firewall-manager/firewall-policies/details/{name}?project={project}",
                    counts={"inbound_rules" if direction == "ingress" else "outbound_rules": len(rows)},
                    attributes={k: v for k, v in {
                        "direction": direction, "priority": str(rule.get("priority")) if rule.get("priority") is not None else None,
                        "targets": ", ".join(rule.get("targetTags") or []) or None, "description": str(rule.get("description") or "")[:200] or None,
                    }.items() if v},
                    relations={d.REL_NETWORK: (f"{COMPUTE}/projects/{project}/global/networks/{network}",)} if network else {},
                    details={"inbound" if direction == "ingress" else "outbound": rows[:100]},
                    flags=tuple(flags), est_monthly_usd=0.0,
                )
                if not out.add(item):
                    return
        out.read(read_firewalls, region="global", actions=actions)

        for region in scope.regions:
            def read_subnets(region=region):
                for subnet in reader.pages(f"{COMPUTE}/projects/{project}/regions/{region}/subnetworks", "items"):
                    name = str(subnet.get("name") or "")
                    network = str(subnet.get("network") or "")
                    item = d.InventoryItem(
                        id=str(subnet.get("selfLink") or f"projects/{project}/regions/{region}/subnetworks/{name}"), kind="compute.subnetwork",
                        category=d.NETWORKS, name=name, region=region, status="active",
                        created_at=rd.iso(subnet.get("creationTimestamp")),
                        console_url=f"{CONSOLE}/networking/subnetworks/details/{region}/{name}?project={project}",
                        attributes={k: v for k, v in {
                            "cidr": subnet.get("ipCidrRange"), "purpose": str(subnet.get("purpose") or "").lower() or None,
                            "google_access": "private" if subnet.get("privateIpGoogleAccess") else "public only",
                            "flow_logs": "on" if (subnet.get("logConfig") or {}).get("enable") else "off",
                            "secondary_ranges": ", ".join(str(r.get("ipCidrRange")) for r in subnet.get("secondaryIpRanges") or []) or None,
                        }.items() if v},
                        relations={d.REL_NETWORK: (network,)} if network else {},
                        flags=() if (subnet.get("logConfig") or {}).get("enable") else (d.FLAG_NO_FLOW_LOGS,),
                        est_monthly_usd=0.0,
                    )
                    if not out.add(item):
                        return
            out.read(read_subnets, region=region, actions=actions)

            def read_routers(region=region):
                for router in reader.pages(f"{COMPUTE}/projects/{project}/regions/{region}/routers", "items"):
                    name = str(router.get("name") or "")
                    nats = router.get("nats") or []
                    item = d.InventoryItem(
                        id=str(router.get("selfLink") or f"projects/{project}/regions/{region}/routers/{name}"), kind="compute.router",
                        category=d.NETWORKS, name=name, region=region, status="active" if nats else "no nat",
                        created_at=rd.iso(router.get("creationTimestamp")),
                        console_url=f"{CONSOLE}/hybrid/routers/details/{region}/{name}?project={project}",
                        counts={"nat_gateways": len(nats)},
                        attributes={k: v for k, v in {"nats": ", ".join(str(n.get("name")) for n in nats) or None}.items() if v},
                        relations={d.REL_NETWORK: (str(router.get("network")),)} if router.get("network") else {},
                        est_monthly_usd=round(32.4 * len(nats), 2) if nats else 0.0,
                        cost_note="Cloud NAT gateway hourly charge plus data processed" if nats else "free without NAT",
                    )
                    if not out.add(item):
                        return
            out.read(read_routers, region=region, actions=actions)

            def read_addresses(region=region):
                for address in reader.pages(f"{COMPUTE}/projects/{project}/regions/{region}/addresses", "items"):
                    name = str(address.get("name") or "")
                    status = str(address.get("status") or "").lower()
                    attached = status == "in_use"
                    item = d.InventoryItem(
                        id=str(address.get("selfLink") or f"projects/{project}/regions/{region}/addresses/{name}"), kind="compute.address",
                        category=d.NETWORKS, name=name, region=region, status="attached" if attached else "unattached",
                        created_at=rd.iso(address.get("creationTimestamp")),
                        console_url=f"{CONSOLE}/networking/addresses/list?project={project}",
                        attributes={k: v for k, v in {
                            "public_ip" if str(address.get("addressType") or "EXTERNAL") == "EXTERNAL" else "internal_ip": address.get("address"),
                            "address_type": str(address.get("addressType") or "EXTERNAL").lower(),
                            "attached_to": ", ".join(str(u).rsplit("/", 1)[-1] for u in address.get("users") or []) or None,
                        }.items() if v},
                        relations={d.REL_SUBNET: (str(address.get("subnetwork")),)} if address.get("subnetwork") else {},
                        flags=(d.FLAG_UNATTACHED_IP,) if not attached and str(address.get("addressType") or "EXTERNAL") == "EXTERNAL" else (),
                        est_monthly_usd=7.3 if str(address.get("addressType") or "EXTERNAL") == "EXTERNAL" else 0.0,
                        cost_note="external address 0.01/hour, attached or not",
                    )
                    if not out.add(item):
                        return
            out.read(read_addresses, region=region, actions=actions)

    def _gke(self, reader, project, scope, out):
        def read():
            for cluster in reader.get(f"{CONTAINER}/projects/{project}/locations/-/clusters").get("clusters") or []:
                location = str(cluster.get("location") or "")
                if _region_of(location) not in scope.regions:
                    continue
                managed, infra_id = _managed(cluster.get("resourceLabels") and {"labels": cluster["resourceLabels"]} or {})
                name = str(cluster.get("name") or "")
                item = d.InventoryItem(
                    id=f"projects/{project}/locations/{location}/clusters/{name}", kind="container.cluster",
                    category=d.KUBERNETES, name=name, region=_region_of(location),
                    status=cluster.get("status"), version=cluster.get("currentMasterVersion"),
                    created_at=rd.iso(cluster.get("createTime")), launchpad_managed=managed, launchpad_infra_id=infra_id,
                    console_url=f"{CONSOLE}/kubernetes/clusters/details/{location}/{name}/details?project={project}",
                    counts={"nodes": int(cluster.get("currentNodeCount") or 0),
                            "node_pools": len(cluster.get("nodePools") or [])},
                    attributes={"mode": "autopilot" if (cluster.get("autopilot") or {}).get("enabled") else "standard",
                                "location": location},
                    est_monthly_usd=_cost("container.cluster"),
                    cost_note="cluster management fee only; nodes and Autopilot pods bill separately",
                )
                if not out.add(item):
                    return
        out.read(read, actions=self.actions_for(d.KUBERNETES))

    def _cloud_run(self, reader, project, scope, out):
        for region in scope.regions:
            def read(region=region):
                for service in reader.pages(f"{RUN}/projects/{project}/locations/{region}/services", "services"):
                    full = str(service.get("name") or "")
                    name = full.rsplit("/", 1)[-1]
                    managed, infra_id = _managed(service)
                    condition = service.get("terminalCondition") or {}
                    item = d.InventoryItem(
                        id=full or f"projects/{project}/locations/{region}/services/{name}", kind="run.service",
                        category=d.CONTAINERS, name=name, region=region,
                        status=condition.get("state"), version=str(service.get("latestReadyRevision") or "").rsplit("/", 1)[-1] or None,
                        created_at=rd.iso(service.get("createTime")), launchpad_managed=managed, launchpad_infra_id=infra_id,
                        console_url=f"{CONSOLE}/run/detail/{region}/{name}/metrics?project={project}",
                        attributes={k: v for k, v in {"url": service.get("uri"), "ingress": service.get("ingress")}.items() if v},
                        cost_note="billed per request and per running instance; free while scaled to zero",
                    )
                    if not out.add(item):
                        return
            out.read(read, region=region, actions=self.actions_for(d.CONTAINERS))

    def _databases(self, reader, project, scope, out):
        def read_sql():
            for instance in reader.pages(f"{SQL}/projects/{project}/instances", "items"):
                region = str(instance.get("region") or "")
                if region not in scope.regions:
                    continue
                managed, infra_id = _managed({"labels": (instance.get("settings") or {}).get("userLabels")})
                name = str(instance.get("name") or "")
                item = d.InventoryItem(
                    id=f"projects/{project}/instances/{name}", kind="sql.instance", category=d.DATABASES, name=name,
                    region=region, status=instance.get("state"), version=instance.get("databaseVersion"),
                    created_at=rd.iso(instance.get("createTime")), launchpad_managed=managed, launchpad_infra_id=infra_id,
                    console_url=f"{CONSOLE}/sql/instances/{name}/overview?project={project}",
                    attributes={k: v for k, v in {
                        "engine": str(instance.get("databaseVersion") or "").split("_")[0].lower() or None,
                        "instance_class": (instance.get("settings") or {}).get("tier"),
                        "availability": (instance.get("settings") or {}).get("availabilityType"),
                    }.items() if v},
                    est_monthly_usd=_cost("sql.instance"), cost_note="smallest tier estimate; see the console for this instance's tier",
                )
                if not out.add(item):
                    return
        out.read(read_sql, actions=tuple(f"{r['api']}/{c}" for r in self._reads() if r["service"] == "cloud_sql" for c in r["calls"]))
        for region in scope.regions:
            def read_redis(region=region):
                for instance in reader.pages(f"{REDIS}/projects/{project}/locations/{region}/instances", "instances"):
                    full = str(instance.get("name") or "")
                    name = full.rsplit("/", 1)[-1]
                    managed, infra_id = _managed(instance)
                    item = d.InventoryItem(
                        id=full, kind="redis.instance", category=d.DATABASES, name=name, region=region,
                        status=instance.get("state"), version=instance.get("redisVersion"),
                        created_at=rd.iso(instance.get("createTime")), launchpad_managed=managed, launchpad_infra_id=infra_id,
                        console_url=f"{CONSOLE}/memorystore/redis/locations/{region}/instances/{name}/details?project={project}",
                        attributes={k: v for k, v in {"engine": "redis", "tier": instance.get("tier"),
                                                      "memory_gb": str(instance["memorySizeGb"]) if instance.get("memorySizeGb") else None}.items() if v},
                        est_monthly_usd=_cost("redis.instance"),
                    )
                    if not out.add(item):
                        return
            out.read(read_redis, region=region,
                     actions=tuple(f"{r['api']}/{c}" for r in self._reads() if r["service"] == "memorystore" for c in r["calls"]))

    def _load_balancers(self, reader, project, scope, out):
        def rule_item(rule, region):
            name = str(rule.get("name") or "")
            managed, infra_id = _managed(rule)
            target = str(rule.get("target") or rule.get("backendService") or "").rsplit("/", 1)[-1]
            return d.InventoryItem(
                id=str(rule.get("selfLink") or f"projects/{project}/regions/{region}/forwardingRules/{name}"),
                kind="compute.forwardingRule", category=d.LOAD_BALANCERS, name=name, region=region,
                created_at=rd.iso(rule.get("creationTimestamp")), launchpad_managed=managed, launchpad_infra_id=infra_id,
                console_url=f"{CONSOLE}/net-services/loadbalancing/list/loadBalancers?project={project}",
                attributes={k: v for k, v in {"scheme": rule.get("loadBalancingScheme"), "address": rule.get("IPAddress"),
                                              "protocol": rule.get("IPProtocol"), "target": target or None}.items() if v},
                est_monthly_usd=_cost("compute.forwardingRule"),
            )

        for region in scope.regions:
            def read(region=region):
                for rule in reader.pages(f"{COMPUTE}/projects/{project}/regions/{region}/forwardingRules", "items"):
                    if not out.add(rule_item(rule, region)):
                        return
            out.read(read, region=region, actions=self.actions_for(d.LOAD_BALANCERS))

        def read_global():
            for rule in reader.pages(f"{COMPUTE}/projects/{project}/global/forwardingRules", "items"):
                if not out.add(rule_item(rule, "global")):
                    return
        out.read(read_global, region="global", actions=self.actions_for(d.LOAD_BALANCERS))

    # ── demo ───────────────────────────────────────────────────────────────────

    def demo_inventory(self, infra, scope: d.DiscoveryScope) -> d.Inventory:
        """Realistic, clearly simulated rows: a few pre-existing resources and this infrastructure's
        own, derived from a hash of the full infrastructure id (never a UUID prefix)."""
        from api.cloud_providers.terraform_layout import resource_name

        project = str(infra.code or "demo-project")
        digest = hashlib.sha256(f"gcp-discovery:{infra.id}".encode()).hexdigest()
        region = scope.regions[0] if scope.regions else (infra.region or "us-central1")
        own = resource_name(infra.id)
        infra_id = str(infra.id)
        team = ["payments", "search", "analytics", "mobile-api"][int(digest[:2], 16) % 4]
        year = 2023 + int(digest[2:4], 16) % 3
        sections = []
        if d.KUBERNETES in scope.categories:
            items = [d.InventoryItem(
                id=f"projects/{project}/locations/{region}/clusters/{team}-gke", kind="container.cluster",
                category=d.KUBERNETES, name=f"{team}-gke", region=region, status="RUNNING", version="1.31.4-gke.1183000",
                created_at=f"{year}-0{1 + int(digest[4:5], 16) % 9}-14T09:12:00+00:00",
                console_url=f"{CONSOLE}/kubernetes/clusters/details/{region}/{team}-gke/details?project={project}",
                counts={"nodes": 3 + int(digest[5:6], 16) % 6, "node_pools": 2},
                attributes={"mode": "standard", "location": region}, est_monthly_usd=72.0,
                cost_note="simulated estimate: cluster management fee only",
            )]
            if infra.compute_type == "gke_autopilot":
                items.append(d.InventoryItem(
                    id=f"projects/{project}/locations/{region}/clusters/{own}-gke", kind="container.cluster",
                    category=d.KUBERNETES, name=f"{own}-gke", region=region, status="RUNNING", version="1.31.4-gke.1183000",
                    launchpad_managed=True, launchpad_infra_id=infra_id,
                    console_url=f"{CONSOLE}/kubernetes/clusters/details/{region}/{own}-gke/details?project={project}",
                    counts={"nodes": 2, "node_pools": 1}, attributes={"mode": "autopilot", "location": region},
                    est_monthly_usd=72.0, cost_note="simulated estimate: cluster management fee only",
                ))
            sections.append(d.Section(d.KUBERNETES, LABELS[d.KUBERNETES], tuple(items), (rd.ok(d.KUBERNETES),)))
        if d.CONTAINERS in scope.categories:
            items = [d.InventoryItem(
                id=f"projects/{project}/locations/{region}/services/{team}-{svc}", kind="run.service", category=d.CONTAINERS,
                name=f"{team}-{svc}", region=region, status="ACTIVE", version=f"{team}-{svc}-0000{n}-abc",
                created_at=f"{year}-1{n}-02T17:40:00+00:00",
                console_url=f"{CONSOLE}/run/detail/{region}/{team}-{svc}/metrics?project={project}",
                attributes={"url": f"https://{team}-{svc}-{digest[6:12]}-uc.a.run.app", "ingress": "INGRESS_TRAFFIC_ALL"},
                cost_note="simulated: billed per request, free while scaled to zero",
            ) for n, svc in enumerate(("api", "worker"), start=1)]
            if infra.compute_type == "cloud_run":
                items.append(d.InventoryItem(
                    id=f"projects/{project}/locations/{region}/services/{own}-web", kind="run.service", category=d.CONTAINERS,
                    name=f"{own}-web", region=region, status="ACTIVE", version=f"{own}-web-00001-lp",
                    launchpad_managed=True, launchpad_infra_id=infra_id,
                    console_url=f"{CONSOLE}/run/detail/{region}/{own}-web/metrics?project={project}",
                    attributes={"url": f"https://{own}-web-{digest[12:18]}-uc.a.run.app", "ingress": "INGRESS_TRAFFIC_ALL"},
                ))
            sections.append(d.Section(d.CONTAINERS, LABELS[d.CONTAINERS], tuple(items), (rd.ok(d.CONTAINERS, region=region),)))
        if d.DATABASES in scope.categories:
            items = (d.InventoryItem(
                id=f"projects/{project}/instances/{team}-pg", kind="sql.instance", category=d.DATABASES, name=f"{team}-pg",
                region=region, status="RUNNABLE", version="POSTGRES_16", created_at=f"{year}-03-21T11:05:00+00:00",
                console_url=f"{CONSOLE}/sql/instances/{team}-pg/overview?project={project}",
                attributes={"engine": "postgres", "instance_class": "db-custom-2-7680", "availability": "REGIONAL"},
                est_monthly_usd=7.5, cost_note="simulated estimate",
            ),)
            sections.append(d.Section(d.DATABASES, LABELS[d.DATABASES], items,
                                      (rd.ok(d.DATABASES), rd.ok(d.DATABASES, region=region))))
        if d.LOAD_BALANCERS in scope.categories:
            items = (d.InventoryItem(
                id=f"projects/{project}/global/forwardingRules/{team}-https", kind="compute.forwardingRule",
                category=d.LOAD_BALANCERS, name=f"{team}-https", region="global", created_at=f"{year}-05-09T08:00:00+00:00",
                console_url=f"{CONSOLE}/net-services/loadbalancing/list/loadBalancers?project={project}",
                attributes={"scheme": "EXTERNAL_MANAGED", "address": f"34.{int(digest[18:20], 16)}.{int(digest[20:22], 16)}.{int(digest[22:24], 16)}",
                            "protocol": "TCP", "target": f"{team}-https-proxy"},
                est_monthly_usd=18.0, cost_note="simulated estimate",
            ),)
            sections.append(d.Section(d.LOAD_BALANCERS, LABELS[d.LOAD_BALANCERS], items,
                                      (rd.ok(d.LOAD_BALANCERS, region=region), rd.ok(d.LOAD_BALANCERS, region="global"))))
        return d.build_inventory(self.provider_id, project, scope, sections, labels=LABELS, simulated=True)
