"""Azure DiscoveryPort: what already exists in the connected resource group, read only.

AKS clusters (with their node pools), Container Apps environments and apps, Azure Database for
PostgreSQL and MySQL flexible servers, Azure Cache for Redis, load balancers and application
gateways, through the ARM list-by-resource-group calls policy.json declares under "discovery" (plain
/read actions since v4). Launchpad's role is scoped to one resource group, so that resource group is
the inventory's scope whatever region each resource lives in; scope.regions is recorded as scanned.
Named fields only are copied: AKS profiles, a container app's template (env) and secrets, a server's
administratorLogin and a gateway's certificates never reach the inventory.

Mock-verified only: never run against a real subscription (real Azure runs are on hold).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from api.cloud_providers import discovery as d
from api.cloud_providers import rest_discovery as rd
from api.cloud_providers.azure import policy_data
from api.cloud_providers.azure.state_backend import arm_url

HERE = str(Path(__file__).resolve().parent)

PORTAL = "https://portal.azure.com/#@/resource"
INFRA_TAG = "launchpad-infra"
MANAGED_TAGS = ("launchpad-managed", "managed-by")
API_VERSIONS = {
    "Microsoft.ContainerService/managedClusters": "2024-05-01",
    "Microsoft.App/managedEnvironments": "2024-03-01",
    "Microsoft.App/containerApps": "2024-03-01",
    "Microsoft.DBforPostgreSQL/flexibleServers": "2022-12-01",
    "Microsoft.DBforMySQL/flexibleServers": "2023-12-30",
    "Microsoft.Cache/redis": "2024-03-01",
    "Microsoft.Network/loadBalancers": "2024-01-01",
    "Microsoft.Network/applicationGateways": "2024-01-01",
    "Microsoft.Network/virtualNetworks": "2024-01-01",
    "Microsoft.Network/networkSecurityGroups": "2024-01-01",
    "Microsoft.Network/publicIPAddresses": "2024-01-01",
}
SERVICE_CATEGORY = {
    "networks": d.NETWORKS,
    "aks": d.KUBERNETES,
    "container_apps": d.CONTAINERS,
    "databases": d.DATABASES,
    "load_balancers": d.LOAD_BALANCERS,
    "resources": None,
}
LABELS = {
    d.NETWORKS: "Networks (virtual networks)",
    d.KUBERNETES: "Kubernetes clusters (AKS)",
    d.CONTAINERS: "Containers (Container Apps)",
    d.DATABASES: "Databases (Azure Database, Azure Cache)",
    d.LOAD_BALANCERS: "Load balancers and application gateways",
}


def _managed(resource: dict) -> tuple[bool, str | None]:
    return rd.managed_by(resource.get("tags"), infra_key=INFRA_TAG, managed_keys=MANAGED_TAGS)


def _cost(resource_type: str) -> float | None:
    return rd.monthly_estimate(HERE, resource_type.lower())


def _props(resource: dict) -> dict:
    return resource.get("properties") if isinstance(resource.get("properties"), dict) else {}


def _portal(resource_id: str) -> str:
    return f"{PORTAL}{resource_id}"


class AzureDiscovery(d.DiscoveryPort):
    provider_id = "azure"

    def __init__(self, adapter, *, session=None, token_for=None):
        self.adapter = adapter
        self._session = session
        self._token_for = token_for

    def section_labels(self) -> dict:
        return dict(LABELS)

    def _reads(self) -> list[dict]:
        return policy_data.discovery()["reads"]

    def required_actions(self) -> tuple:
        return tuple(policy_data.discovery_actions())

    def actions_for(self, category) -> tuple:
        return tuple(sorted({read["action"] for read in self._reads() if SERVICE_CATEGORY[read["service"]] == category}))

    def _arm_token(self, credentials) -> str:
        from api.cloud_providers.azure.cluster_access import (
            ClusterAccessError,
            token_for_audience,
        )

        token_for = self._token_for or (lambda creds, audience: token_for_audience(creds, audience, session=self._session))
        try:
            return token_for(credentials, "arm")
        except ClusterAccessError as e:
            raise d.DiscoveryUnavailable(str(e)) from None

    # ── real path ──────────────────────────────────────────────────────────────

    def discover(self, infra, credentials: dict, scope: d.DiscoveryScope) -> d.Inventory:
        if not credentials.get("ARM_SUBSCRIPTION_ID") or not credentials.get("ARM_TENANT_ID"):
            raise d.DiscoveryUnavailable("Azure discovery needs the infrastructure's subscription and tenant")
        subscription = credentials["ARM_SUBSCRIPTION_ID"]
        resource_group = self.adapter.terraform_scope(infra)
        token = self._arm_token(credentials)
        reader = rd.RestReader(lambda: token, scope, session=self._session)
        base = f"{arm_url()}/subscriptions/{subscription}/resourceGroups/{resource_group}/providers"
        readers = {
            d.NETWORKS: self._networks,
            d.KUBERNETES: self._aks,
            d.CONTAINERS: self._container_apps,
            d.DATABASES: self._databases,
            d.LOAD_BALANCERS: self._load_balancers,
        }
        sections = []
        for category in scope.categories:
            if category not in readers:
                continue
            collector = rd.Collector(category, LABELS[category], scope)
            readers[category](reader, base, collector)
            sections.append(collector.section())
        return d.build_inventory(self.provider_id, subscription, scope, sections, labels=LABELS)

    def _list(self, reader, base, resource_type):
        url = f"{base}/{resource_type}"
        yield from reader.pages(url, "value", {"api-version": API_VERSIONS[resource_type]}, next_link="nextLink")

    def _networks(self, reader, base, out):
        """Virtual networks (with their subnets as rows), network security groups (rules summarized,
        open-to-the-world flagged) and public IP addresses (unattached flagged), in the resource group."""

        def read_vnets():
            for vnet in self._list(reader, base, "Microsoft.Network/virtualNetworks"):
                props = _props(vnet)
                managed, infra_id = _managed(vnet)
                vnet_id = str(vnet.get("id") or "")
                subnets = props.get("subnets") or []
                prefixes = (props.get("addressSpace") or {}).get("addressPrefixes") or []
                item = d.InventoryItem(
                    id=vnet_id, kind="microsoft.network/virtualnetworks", category=d.NETWORKS,
                    name=str(vnet.get("name") or ""), region=vnet.get("location"), status=props.get("provisioningState"),
                    created_at=rd.iso((vnet.get("systemData") or {}).get("createdAt")),
                    launchpad_managed=managed, launchpad_infra_id=infra_id, console_url=_portal(vnet_id),
                    counts={"subnets": len(subnets), "peerings": len(props.get("virtualNetworkPeerings") or [])},
                    attributes={k: v for k, v in {
                        "cidr": ", ".join(str(p) for p in prefixes) or None,
                        "ddos_protection": "yes" if props.get("enableDdosProtection") else "no",
                    }.items() if v},
                    tags=d.clean_tags(vnet.get("tags")),
                    flags=(d.FLAG_UNTAGGED,) if not vnet.get("tags") else (), est_monthly_usd=0.0,
                    cost_note="free; peering, NAT and public addresses bill",
                )
                if not out.add(item):
                    return
                for subnet in subnets:
                    sprops = _props(subnet)
                    nsg = (sprops.get("networkSecurityGroup") or {}).get("id")
                    nat = (sprops.get("natGateway") or {}).get("id")
                    subnet_id = str(subnet.get("id") or f"{vnet_id}/subnets/{subnet.get('name')}")
                    sub_item = d.InventoryItem(
                        id=subnet_id, kind="microsoft.network/virtualnetworks/subnets", category=d.NETWORKS,
                        name=str(subnet.get("name") or ""), region=vnet.get("location"), status=sprops.get("provisioningState"),
                        console_url=_portal(vnet_id), launchpad_managed=managed, launchpad_infra_id=infra_id,
                        counts={"ip_configurations": len(sprops.get("ipConfigurations") or [])},
                        attributes={k: v for k, v in {
                            "cidr": sprops.get("addressPrefix") or ", ".join(str(p) for p in sprops.get("addressPrefixes") or []) or None,
                            "nat_gateway": str(nat).rsplit("/", 1)[-1] if nat else None,
                            "exposure": "private" if (sprops.get("defaultOutboundAccess") is False or nat) else "default outbound",
                            "delegation": ", ".join(str((dl.get("properties") or {}).get("serviceName") or "") for dl in sprops.get("delegations") or []) or None,
                        }.items() if v},
                        relations={k: v for k, v in {d.REL_NETWORK: (vnet_id,), d.REL_FIREWALL: (str(nsg),) if nsg else ()}.items() if v},
                        est_monthly_usd=0.0,
                    )
                    if not out.add(sub_item):
                        return
        out.read(read_vnets, actions=("Microsoft.Network/virtualNetworks/read",))

        def read_nsgs():
            for nsg in self._list(reader, base, "Microsoft.Network/networkSecurityGroups"):
                props = _props(nsg)
                managed, infra_id = _managed(nsg)
                nsg_id = str(nsg.get("id") or "")
                inbound, outbound = [], []
                for rule in sorted(props.get("securityRules") or [], key=lambda r: int((r.get("properties") or {}).get("priority") or 0)):
                    rp = rule.get("properties") or {}
                    row = {
                        "priority": int(rp.get("priority") or 0), "action": str(rp.get("access") or "").lower(),
                        "protocol": str(rp.get("protocol") or "*").replace("*", "all").lower(),
                        "ports": str(rp.get("destinationPortRange") or ", ".join(rp.get("destinationPortRanges") or []) or "*").replace("*", "all"),
                        "source": str(rp.get("sourceAddressPrefix") or ", ".join(rp.get("sourceAddressPrefixes") or []) or "*"),
                        "name": str(rule.get("name") or ""),
                    }
                    (inbound if str(rp.get("direction") or "Inbound") == "Inbound" else outbound).append(row)
                world = [r for r in inbound if r["action"] == "allow" and r["source"] in ("*", "Internet", "0.0.0.0/0", "::/0")]
                flags = []
                if world:
                    web_only = all(r["protocol"] == "tcp" and r["ports"] in ("80", "443", "80, 443", "443, 80") for r in world)
                    flags.append(d.FLAG_OPEN_WEB if web_only else d.FLAG_OPEN_TO_WORLD)
                if not nsg.get("tags"):
                    flags.append(d.FLAG_UNTAGGED)
                attached = [str(x.get("id") or "") for x in (props.get("subnets") or []) + (props.get("networkInterfaces") or [])]
                item = d.InventoryItem(
                    id=nsg_id, kind="microsoft.network/networksecuritygroups", category=d.NETWORKS,
                    name=str(nsg.get("name") or ""), region=nsg.get("location"),
                    status="open to the world" if d.FLAG_OPEN_TO_WORLD in flags else "web only" if d.FLAG_OPEN_WEB in flags else "restricted",
                    created_at=rd.iso((nsg.get("systemData") or {}).get("createdAt")),
                    launchpad_managed=managed, launchpad_infra_id=infra_id, console_url=_portal(nsg_id),
                    counts={"inbound_rules": len(inbound), "outbound_rules": len(outbound), "attached": len(attached)},
                    relations={d.REL_SUBNET: tuple(a for a in attached if "/subnets/" in a)} if any("/subnets/" in a for a in attached) else {},
                    details={"inbound": inbound[:100], "outbound": outbound[:100]}, tags=d.clean_tags(nsg.get("tags")),
                    flags=tuple(flags), est_monthly_usd=0.0,
                )
                if not out.add(item):
                    return
        out.read(read_nsgs, actions=("Microsoft.Network/networkSecurityGroups/read",))

        def read_public_ips():
            for ip in self._list(reader, base, "Microsoft.Network/publicIPAddresses"):
                props = _props(ip)
                managed, infra_id = _managed(ip)
                ip_id = str(ip.get("id") or "")
                attached_to = (props.get("ipConfiguration") or {}).get("id") or (props.get("natGateway") or {}).get("id")
                item = d.InventoryItem(
                    id=ip_id, kind="microsoft.network/publicipaddresses", category=d.NETWORKS,
                    name=str(ip.get("name") or ""), region=ip.get("location"), status="attached" if attached_to else "unattached",
                    created_at=rd.iso((ip.get("systemData") or {}).get("createdAt")),
                    launchpad_managed=managed, launchpad_infra_id=infra_id, console_url=_portal(ip_id),
                    attributes={k: v for k, v in {
                        "public_ip": props.get("ipAddress"), "allocation": str(props.get("publicIPAllocationMethod") or "").lower() or None,
                        "sku": (ip.get("sku") or {}).get("name"), "attached_to": str(attached_to).rsplit("/", 1)[-1] if attached_to else None,
                        "dns_name": (props.get("dnsSettings") or {}).get("fqdn"),
                    }.items() if v},
                    relations={d.REL_PARENT: (str(attached_to),)} if attached_to else {},
                    tags=d.clean_tags(ip.get("tags")),
                    flags=((d.FLAG_UNATTACHED_IP,) if not attached_to else ()) + ((d.FLAG_UNTAGGED,) if not ip.get("tags") else ()),
                    est_monthly_usd=3.65, cost_note="standard public IP about 0.005/hour, attached or not",
                )
                if not out.add(item):
                    return
        out.read(read_public_ips, actions=("Microsoft.Network/publicIPAddresses/read",))

    def _aks(self, reader, base, out):
        def read():
            for cluster in self._list(reader, base, "Microsoft.ContainerService/managedClusters"):
                props = _props(cluster)
                managed, infra_id = _managed(cluster)
                pools = props.get("agentPoolProfiles") or []
                item = d.InventoryItem(
                    id=str(cluster.get("id") or ""), kind="microsoft.containerservice/managedclusters",
                    category=d.KUBERNETES, name=str(cluster.get("name") or ""), region=cluster.get("location"),
                    status=props.get("provisioningState"), version=props.get("currentKubernetesVersion") or props.get("kubernetesVersion"),
                    created_at=rd.iso((cluster.get("systemData") or {}).get("createdAt")),
                    launchpad_managed=managed, launchpad_infra_id=infra_id, console_url=_portal(str(cluster.get("id") or "")),
                    counts={"nodes": sum(int(p.get("count") or 0) for p in pools), "node_pools": len(pools)},
                    attributes={k: v for k, v in {
                        "mode": "automatic" if (cluster.get("sku") or {}).get("name") == "Automatic" else "standard",
                        "tier": (cluster.get("sku") or {}).get("tier"), "power": (props.get("powerState") or {}).get("code"),
                    }.items() if v},
                    est_monthly_usd=_cost("Microsoft.ContainerService/managedClusters"),
                    cost_note="control plane only; node pools bill as virtual machine scale sets",
                )
                if not out.add(item):
                    return
        out.read(read, actions=self.actions_for(d.KUBERNETES))

    def _container_apps(self, reader, base, out):
        def read_environments():
            for env in self._list(reader, base, "Microsoft.App/managedEnvironments"):
                props = _props(env)
                managed, infra_id = _managed(env)
                item = d.InventoryItem(
                    id=str(env.get("id") or ""), kind="microsoft.app/managedenvironments", category=d.CONTAINERS,
                    name=str(env.get("name") or ""), region=env.get("location"), status=props.get("provisioningState"),
                    created_at=rd.iso((env.get("systemData") or {}).get("createdAt")),
                    launchpad_managed=managed, launchpad_infra_id=infra_id, console_url=_portal(str(env.get("id") or "")),
                    attributes={k: v for k, v in {"type": "environment", "default_domain": props.get("defaultDomain")}.items() if v},
                    cost_note="the environment is free; apps bill per vCPU-second and request",
                )
                if not out.add(item):
                    return
        out.read(read_environments, actions=("Microsoft.App/managedEnvironments/read",))

        def read_apps():
            for app in self._list(reader, base, "Microsoft.App/containerApps"):
                props = _props(app)
                managed, infra_id = _managed(app)
                config = props.get("configuration") if isinstance(props.get("configuration"), dict) else {}
                ingress = config.get("ingress") if isinstance(config.get("ingress"), dict) else {}
                item = d.InventoryItem(
                    id=str(app.get("id") or ""), kind="microsoft.app/containerapps", category=d.CONTAINERS,
                    name=str(app.get("name") or ""), region=app.get("location"),
                    status=props.get("runningStatus") or props.get("provisioningState"),
                    version=props.get("latestReadyRevisionName") or props.get("latestRevisionName"),
                    created_at=rd.iso((app.get("systemData") or {}).get("createdAt")),
                    launchpad_managed=managed, launchpad_infra_id=infra_id, console_url=_portal(str(app.get("id") or "")),
                    attributes={k: v for k, v in {
                        "type": "app", "fqdn": ingress.get("fqdn"),
                        "exposure": ("external" if ingress.get("external") else "internal") if ingress else None,
                        "hosted_in": str(props.get("environmentId") or props.get("managedEnvironmentId") or "").rsplit("/", 1)[-1] or None,
                    }.items() if v},
                )
                if not out.add(item):
                    return
        out.read(read_apps, actions=("Microsoft.App/containerApps/read",))

    def _databases(self, reader, base, out):
        servers = (
            ("Microsoft.DBforPostgreSQL/flexibleServers", "postgres", "Microsoft.DBforPostgreSQL/flexibleServers/*"),
            ("Microsoft.DBforMySQL/flexibleServers", "mysql", "Microsoft.DBforMySQL/flexibleServers/*"),
        )
        for resource_type, engine, action in servers:
            def read(resource_type=resource_type, engine=engine):
                for server in self._list(reader, base, resource_type):
                    props = _props(server)
                    managed, infra_id = _managed(server)
                    item = d.InventoryItem(
                        id=str(server.get("id") or ""), kind=resource_type.lower(), category=d.DATABASES,
                        name=str(server.get("name") or ""), region=server.get("location"), status=props.get("state"),
                        version=props.get("version"), created_at=rd.iso((server.get("systemData") or {}).get("createdAt")),
                        launchpad_managed=managed, launchpad_infra_id=infra_id, console_url=_portal(str(server.get("id") or "")),
                        attributes={k: v for k, v in {
                            "engine": engine, "instance_class": (server.get("sku") or {}).get("name"),
                            "storage_gb": str((props.get("storage") or {}).get("storageSizeGB")) if (props.get("storage") or {}).get("storageSizeGB") else None,
                            "availability": (props.get("highAvailability") or {}).get("mode"),
                        }.items() if v},
                        est_monthly_usd=_cost(resource_type), cost_note="smallest tier estimate",
                    )
                    if not out.add(item):
                        return
            out.read(read, actions=(action,))

        def read_redis():
            for cache in self._list(reader, base, "Microsoft.Cache/redis"):
                props = _props(cache)
                managed, infra_id = _managed(cache)
                sku = props.get("sku") if isinstance(props.get("sku"), dict) else {}
                item = d.InventoryItem(
                    id=str(cache.get("id") or ""), kind="microsoft.cache/redis", category=d.DATABASES,
                    name=str(cache.get("name") or ""), region=cache.get("location"), status=props.get("provisioningState"),
                    version=props.get("redisVersion"), launchpad_managed=managed, launchpad_infra_id=infra_id,
                    console_url=_portal(str(cache.get("id") or "")),
                    attributes={k: v for k, v in {"engine": "redis", "tier": sku.get("name"),
                                                  "size": f"{sku.get('family')}{sku.get('capacity')}" if sku.get("family") else None}.items() if v},
                    est_monthly_usd=_cost("Microsoft.Cache/redis"),
                )
                if not out.add(item):
                    return
        out.read(read_redis, actions=("Microsoft.Cache/redis/*",))

    def _load_balancers(self, reader, base, out):
        def read_lbs():
            for lb in self._list(reader, base, "Microsoft.Network/loadBalancers"):
                props = _props(lb)
                managed, infra_id = _managed(lb)
                frontends = props.get("frontendIPConfigurations") or []
                public = any((f.get("properties") or {}).get("publicIPAddress") for f in frontends)
                item = d.InventoryItem(
                    id=str(lb.get("id") or ""), kind="microsoft.network/loadbalancers", category=d.LOAD_BALANCERS,
                    name=str(lb.get("name") or ""), region=lb.get("location"), status=props.get("provisioningState"),
                    launchpad_managed=managed, launchpad_infra_id=infra_id, console_url=_portal(str(lb.get("id") or "")),
                    counts={"frontends": len(frontends), "rules": len(props.get("loadBalancingRules") or [])},
                    attributes={k: v for k, v in {"lb_type": "load_balancer", "scheme": "public" if public else "internal",
                                                  "tier": (lb.get("sku") or {}).get("name")}.items() if v},
                    est_monthly_usd=_cost("Microsoft.Network/loadBalancers"),
                )
                if not out.add(item):
                    return
        out.read(read_lbs, actions=("Microsoft.Network/loadBalancers/read",))

        def read_gateways():
            for gw in self._list(reader, base, "Microsoft.Network/applicationGateways"):
                props = _props(gw)
                managed, infra_id = _managed(gw)
                item = d.InventoryItem(
                    id=str(gw.get("id") or ""), kind="microsoft.network/applicationgateways", category=d.LOAD_BALANCERS,
                    name=str(gw.get("name") or ""), region=gw.get("location"),
                    status=props.get("operationalState") or props.get("provisioningState"),
                    launchpad_managed=managed, launchpad_infra_id=infra_id, console_url=_portal(str(gw.get("id") or "")),
                    counts={"listeners": len(props.get("httpListeners") or [])},
                    attributes={k: v for k, v in {"lb_type": "application_gateway", "tier": (props.get("sku") or {}).get("tier")}.items() if v},
                    est_monthly_usd=_cost("Microsoft.Network/applicationGateways"),
                )
                if not out.add(item):
                    return
        out.read(read_gateways, actions=("Microsoft.Network/applicationGateways/read",))

    # ── demo ───────────────────────────────────────────────────────────────────

    def demo_inventory(self, infra, scope: d.DiscoveryScope) -> d.Inventory:
        from api.cloud_providers.terraform_layout import resource_name

        subscription = str(infra.code or "00000000-0000-0000-0000-000000000000")
        resource_group = self.adapter._scripted_resource_group(infra)
        digest = hashlib.sha256(f"azure-discovery:{infra.id}".encode()).hexdigest()
        region = scope.regions[0] if scope.regions else (infra.region or "eastus")
        own = resource_name(infra.id)
        infra_id = str(infra.id)
        team = ["payments", "search", "analytics", "mobile-api"][int(digest[:2], 16) % 4]
        year = 2023 + int(digest[2:4], 16) % 3
        base = f"/subscriptions/{subscription}/resourceGroups/{resource_group}/providers"
        sections = []
        if d.KUBERNETES in scope.categories:
            items = [d.InventoryItem(
                id=f"{base}/Microsoft.ContainerService/managedClusters/{team}-aks", kind="microsoft.containerservice/managedclusters",
                category=d.KUBERNETES, name=f"{team}-aks", region=region, status="Succeeded", version="1.31.3",
                created_at=f"{year}-0{1 + int(digest[4:5], 16) % 9}-14T09:12:00+00:00",
                console_url=_portal(f"{base}/Microsoft.ContainerService/managedClusters/{team}-aks"),
                counts={"nodes": 3 + int(digest[5:6], 16) % 6, "node_pools": 2},
                attributes={"mode": "standard", "tier": "Standard", "power": "Running"}, est_monthly_usd=0.0,
                cost_note="simulated: free control plane, node pools bill separately",
            )]
            if infra.compute_type == "aks":
                items.append(d.InventoryItem(
                    id=f"{base}/Microsoft.ContainerService/managedClusters/{own}-aks", kind="microsoft.containerservice/managedclusters",
                    category=d.KUBERNETES, name=f"{own}-aks", region=region, status="Succeeded", version="1.31.3",
                    launchpad_managed=True, launchpad_infra_id=infra_id,
                    console_url=_portal(f"{base}/Microsoft.ContainerService/managedClusters/{own}-aks"),
                    counts={"nodes": 2, "node_pools": 1}, attributes={"mode": "automatic", "tier": "Standard", "power": "Running"},
                    est_monthly_usd=0.0, cost_note="simulated: free control plane, node pools bill separately",
                ))
            sections.append(d.Section(d.KUBERNETES, LABELS[d.KUBERNETES], tuple(items), (rd.ok(d.KUBERNETES),)))
        if d.CONTAINERS in scope.categories:
            items = [
                d.InventoryItem(
                    id=f"{base}/Microsoft.App/managedEnvironments/{team}-env", kind="microsoft.app/managedenvironments",
                    category=d.CONTAINERS, name=f"{team}-env", region=region, status="Succeeded",
                    created_at=f"{year}-11-02T17:40:00+00:00", console_url=_portal(f"{base}/Microsoft.App/managedEnvironments/{team}-env"),
                    attributes={"type": "environment", "default_domain": f"{digest[6:14]}.{region}.azurecontainerapps.io"},
                ),
                d.InventoryItem(
                    id=f"{base}/Microsoft.App/containerApps/{team}-api", kind="microsoft.app/containerapps", category=d.CONTAINERS,
                    name=f"{team}-api", region=region, status="Running", version=f"{team}-api--0000{1 + int(digest[14:15], 16) % 8}",
                    created_at=f"{year}-11-03T08:00:00+00:00", console_url=_portal(f"{base}/Microsoft.App/containerApps/{team}-api"),
                    attributes={"type": "app", "fqdn": f"{team}-api.{digest[6:14]}.{region}.azurecontainerapps.io",
                                "exposure": "external", "hosted_in": f"{team}-env"},
                ),
            ]
            if infra.compute_type == "container_apps":
                items.append(d.InventoryItem(
                    id=f"{base}/Microsoft.App/containerApps/{own}-web", kind="microsoft.app/containerapps", category=d.CONTAINERS,
                    name=f"{own}-web", region=region, status="Running", version=f"{own}-web--00001",
                    launchpad_managed=True, launchpad_infra_id=infra_id, console_url=_portal(f"{base}/Microsoft.App/containerApps/{own}-web"),
                    attributes={"type": "app", "fqdn": f"{own}-web.{digest[16:24]}.{region}.azurecontainerapps.io",
                                "exposure": "external", "hosted_in": f"{own}-env"},
                ))
            sections.append(d.Section(d.CONTAINERS, LABELS[d.CONTAINERS], tuple(items), (rd.ok(d.CONTAINERS), rd.ok(d.CONTAINERS))))
        if d.DATABASES in scope.categories:
            items = (d.InventoryItem(
                id=f"{base}/Microsoft.DBforPostgreSQL/flexibleServers/{team}-pg", kind="microsoft.dbforpostgresql/flexibleservers",
                category=d.DATABASES, name=f"{team}-pg", region=region, status="Ready", version="16",
                created_at=f"{year}-03-21T11:05:00+00:00", console_url=_portal(f"{base}/Microsoft.DBforPostgreSQL/flexibleServers/{team}-pg"),
                attributes={"engine": "postgres", "instance_class": "Standard_D2ds_v4", "storage_gb": "128", "availability": "ZoneRedundant"},
                est_monthly_usd=13.5, cost_note="simulated estimate",
            ),)
            sections.append(d.Section(d.DATABASES, LABELS[d.DATABASES], items, tuple(rd.ok(d.DATABASES) for _ in range(3))))
        if d.LOAD_BALANCERS in scope.categories:
            items = (d.InventoryItem(
                id=f"{base}/Microsoft.Network/loadBalancers/{team}-lb", kind="microsoft.network/loadbalancers",
                category=d.LOAD_BALANCERS, name=f"{team}-lb", region=region, status="Succeeded",
                console_url=_portal(f"{base}/Microsoft.Network/loadBalancers/{team}-lb"),
                counts={"frontends": 1, "rules": 2}, attributes={"lb_type": "load_balancer", "scheme": "public", "tier": "Standard"},
                est_monthly_usd=18.0, cost_note="simulated estimate",
            ),)
            sections.append(d.Section(d.LOAD_BALANCERS, LABELS[d.LOAD_BALANCERS], items, (rd.ok(d.LOAD_BALANCERS), rd.ok(d.LOAD_BALANCERS))))
        return d.build_inventory(self.provider_id, subscription, scope, sections, labels=LABELS, simulated=True)
