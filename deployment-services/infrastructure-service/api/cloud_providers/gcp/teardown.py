"""GCP TeardownPort: everything Launchpad created in one project for one infrastructure.

Found two ways, so strays show up even when Terraform state is lost: by the label contract
(launchpad-infra=<id>) on resources that take labels, and by the infrastructure's name prefix
lp-<hash> (terraform_layout.resource_name) on networking that cannot be labelled. A GKE Ingress load
balancer is followed from its forwarding rule (on the network or on the reserved ingress address) to
its proxy, URL map, backend services and health checks. Calls run as launchpad-deployer through the
keyless token; Launchpad cannot remove its own access (pool, provider, service accounts, custom role,
buckets), so revoke_access returns those as manual steps for delete_gcp_launchpad.sh.

Mock-verified only: never run against a real project (real GCP runs are on hold).
"""
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from api.cloud_providers import endpoints
from api.cloud_providers import rest_teardown as rt
from api.cloud_providers.teardown import Resource, TeardownPort, VerifyReport
from shared.tag_contract import INFRA, tag_key

COSTS_DIR = str(Path(__file__).resolve().parent)
SCRIPT = "delete_gcp_launchpad.sh"


def _api(service, version):

    return f"{endpoints.url('gcp', service)}/{version}"


def compute_api():
    return _api("compute", "compute/v1")

PEERING = "servicenetworking-googleapis-com"


@dataclass(frozen=True)
class Found:
    kind: str
    name: str
    location: str
    url: str
    owner: str


class GcpTeardown(TeardownPort):
    def __init__(self, adapter, infra, *, session=None):
        from api.cloud_providers.terraform_layout import resource_name

        self.adapter = adapter
        self.infra = infra
        identity = infra.provider_identity if isinstance(infra.provider_identity, dict) else {}
        self.project = adapter.terraform_scope(infra)
        self.project_number = str(identity.get("project_number") or "")
        self.region = infra.region
        self.name = resource_name(infra.id)
        self.network = f"{self.name}-vpc"
        self.label_key = tag_key(adapter.provider_id, INFRA)
        self.infra_id = str(infra.id)
        self.state_bucket = adapter.terraform_identity(infra)["state_bucket"]
        self._session = session
        self._client = None

    @property
    def client(self):
        if self._client is None:
            self._client = rt.RestClient(rt.unavailable_on_failure(lambda: self.adapter._deployer_token(self.infra).token),
                                         self._session)
        return self._client

    def _labelled(self, item, labels_field="labels"):
        labels = item
        for part in labels_field.split("."):
            labels = (labels or {}).get(part) or {}
        return labels.get(self.label_key) == self.infra_id

    def _prefixed(self, item):
        return str(item.get("name", "")).startswith(f"{self.name}-")

    def _pages(self, url, key, params=None):
        params = dict(params or {})
        while True:
            page = self.client.call("GET", url, params=params)
            yield from page.get(key) or []
            token = page.get("nextPageToken")
            if not token:
                return
            params["pageToken"] = token

    def _aggregated(self, kind):
        params = {}
        while True:
            page = self.client.call("GET", f"{compute_api()}/projects/{self.project}/aggregated/{kind}", params=params)
            for scope in (page.get("items") or {}).values():
                yield from scope.get(kind) or []
            token = page.get("nextPageToken")
            if not token:
                return
            params["pageToken"] = token

    def _global(self, kind):
        return self._pages(f"{compute_api()}/projects/{self.project}/global/{kind}", "items")

    @staticmethod
    def _where(item):
        scope = item.get("zone") or item.get("region") or "global"
        return scope.rsplit("/", 1)[-1]

    def _on_network(self, item):
        return str(item.get("network", "")).endswith(f"/networks/{self.network}")

    def _compute(self, kind, items, owner):
        return [Found(kind, i["name"], self._where(i), i["selfLink"], owner) for i in items]

    def _scanners(self):
        """(scope, list function) in deletion order: what uses a thing comes before the thing."""
        p, r = self.project, self.region
        run = f"{_api('run', 'v2')}/projects/{p}/locations/{r}/services"
        gke = f"{_api('container', 'v1')}/projects/{p}/locations"
        sql = f"{_api('sqladmin', 'v1')}/projects/{p}/instances"
        return [
            ("run", lambda: [
                Found("run.service", s["name"].rsplit("/", 1)[-1], r, f"{_api('run', 'v2')}/{s['name']}", "sweep")
                for s in self._pages(run, "services") if self._labelled(s)]),
            ("gke", lambda: [
                Found("container.cluster", c["name"], c["location"], f"{gke}/{c['location']}/clusters/{c['name']}",
                      "terraform")
                for c in self.client.call("GET", f"{gke}/-/clusters").get("clusters") or []
                if self._labelled(c, "resourceLabels")]),
            ("compute.instances", lambda: self._compute(
                "compute.instance", [i for i in self._aggregated("instances") if self._labelled(i)], "terraform")),
            ("sql", lambda: [
                Found("sql.instance", i["name"], i.get("region", r), f"{sql}/{i['name']}", "terraform")
                for i in self._pages(sql, "items") if self._labelled(i, "settings.userLabels")]),
            ("redis", lambda: self._named(
                "redis.instance", f"{_api('redis', 'v1')}/projects/{p}/locations/{r}/instances", "instances",
                _api("redis", "v1"))),
            ("artifacts", lambda: self._named(
                "artifactregistry.repository",
                f"{_api('artifactregistry', 'v1')}/projects/{p}/locations/{r}/repositories", "repositories",
                _api("artifactregistry", "v1"))),
            ("secrets", lambda: self._named(
                "secretmanager.secret", f"{_api('secretmanager', 'v1')}/projects/{p}/secrets", "secrets",
                _api("secretmanager", "v1"), location="global")),
            ("compute.loadBalancers", self._load_balancers),
            ("compute.negs", lambda: self._compute(
                "compute.networkEndpointGroup",
                [n for n in self._aggregated("networkEndpointGroups") if self._on_network(n)], "sweep")),
            ("compute.firewalls", lambda: self._compute(
                "compute.firewall", [f for f in self._global("firewalls") if self._on_network(f)], "sweep")),
            ("compute.peerings", lambda: [
                Found("compute.peering", peering["name"], "global", f"{n['selfLink']}/removePeering#{peering['name']}",
                      "terraform")
                for n in self._own_network() for peering in n.get("peerings") or []]),
            ("compute.routers", lambda: self._compute(
                "compute.router", [i for i in self._aggregated("routers") if self._prefixed(i)], "terraform")),
            ("compute.addresses", lambda: self._compute(
                "compute.address", [a for a in self._aggregated("addresses") if self._prefixed(a) and a.get("region")],
                "terraform")),
            ("compute.globalAddresses", lambda: self._compute(
                "compute.globalAddress", [a for a in self._global("addresses") if self._prefixed(a)], "terraform")),
            ("compute.subnetworks", lambda: self._compute(
                "compute.subnetwork", [s for s in self._aggregated("subnetworks") if self._prefixed(s)], "terraform")),
            ("compute.networks", lambda: self._compute("compute.network", self._own_network(), "terraform")),
            ("storage.state", self._state_objects),
        ]

    def _scan(self, scan, only=None):
        return [found for scope, fn in self._scanners() if only in (None, scope) for found in scan.run(scope, fn)]

    def _named(self, kind, url, key, base, location=None):
        return [Found(kind, i["name"].rsplit("/", 1)[-1], location or self.region, f"{base}/{i['name']}", "terraform")
                for i in self._pages(url, key) if self._labelled(i)]

    def _own_network(self):
        return [n for n in self._global("networks") if n["name"] == self.network]

    def _load_balancers(self):
        ingress_ips = {a.get("address") for a in self._global("addresses") if a["name"] == f"{self.name}-ingress"}
        rules = [f for f in [*self._aggregated("forwardingRules"), *self._global("forwardingRules")]
                 if self._on_network(f) or f.get("IPAddress") in ingress_ips - {None}]
        found, seen = [], set()
        for rule in rules:
            if rule["selfLink"] in seen:
                continue
            seen.add(rule["selfLink"])
            found.append(Found("compute.forwardingRule", rule["name"], self._where(rule), rule["selfLink"], "sweep"))
            self._follow(rule.get("target"), found, seen)
        for kind, url in self._recorded_chain():
            if url not in seen and self._exists(url):
                seen.add(url)
                found.append(Found(kind, url.rsplit("/", 1)[-1], "global", url, "sweep"))
        if self.record_chain:
            self._remember_chain(found)
        return found

    # The chain behind a forwarding rule is only reachable from the rule. Its delete is asynchronous,
    # so a proxy can still be "in use" when the rule is already gone: sweep remembers what it found
    # (infra.metadata) so a later sweep and verify still see the rest of the chain.
    record_chain = False
    _CHAIN_KEY = "teardown_lb_chain"

    def _recorded_chain(self):
        return [(e["kind"], e["url"]) for e in (self.infra.metadata or {}).get(self._CHAIN_KEY) or []]

    def _remember_chain(self, found):
        from api.models.infrastructure import Infrastructure

        known = {url for _kind, url in self._recorded_chain()}
        new = [(f.kind, f.url) for f in found if f.url not in known and f.kind != "compute.forwardingRule"]
        if not new:
            return
        metadata = dict(self.infra.metadata or {})
        metadata[self._CHAIN_KEY] = [*metadata.get(self._CHAIN_KEY, []), *({"kind": k, "url": u} for k, u in new)]
        Infrastructure.objects.filter(id=self.infra.id).update(metadata=metadata)
        self.infra.metadata = metadata

    def _exists(self, url):
        try:
            self.client.call("GET", url)
        except rt.NotFound:
            return False
        return True

    _CHAIN = (("/targetHttpProxies/", "compute.targetHttpProxy"), ("/targetHttpsProxies/", "compute.targetHttpsProxy"),
              ("/urlMaps/", "compute.urlMap"), ("/backendServices/", "compute.backendService"),
              ("/healthChecks/", "compute.healthCheck"))

    def _follow(self, url, found, seen):
        kind = next((k for marker, k in self._CHAIN if marker in str(url or "")), None)
        if kind is None or url in seen:
            return
        seen.add(url)
        found.append(Found(kind, url.rsplit("/", 1)[-1], "global", url, "sweep"))
        try:
            item = self.client.call("GET", url)
        except rt.NotFound:
            return
        links = [item.get("urlMap"), item.get("defaultService"), *(item.get("healthChecks") or [])]
        for matcher in item.get("pathMatchers") or []:
            links.append(matcher.get("defaultService"))
            links += [rule.get("service") for rule in matcher.get("pathRules") or []]
        for link in links:
            self._follow(link, found, seen)

    def _state_objects(self):
        url = f"{_api('storage', 'storage/v1')}/b/{self.state_bucket}/o"
        objects = self._pages(url, "items", {"prefix": f"infra/{self.infra_id}/", "versions": "true"})
        return [Found("storage.objects", f"gs://{self.state_bucket}/{o['name']}#{o['generation']}", self.region,
                      f"{url}/{quote(o['name'], safe='')}?generation={o['generation']}", "terraform")
                for o in objects]

    def _resource(self, found: Found, **extra) -> Resource:
        return rt.priced(
            rt.costs(COSTS_DIR), found.kind, kind=f"gcp:{found.kind}", id=found.url, name=found.name,
            location=found.location, owner=found.owner, manual_commands=(self._command(found),), **extra,
        )

    def _command(self, found: Found) -> str:
        p = f"--project {self.project}"
        if found.kind == "storage.objects":
            return f"gcloud storage rm '{found.name}'"
        if found.kind == "compute.peering":
            return f"gcloud compute networks peerings delete {found.name} --network {self.network} {p} --quiet"
        return f"{self._script_command()}   # or delete {found.kind} {found.name} in the console"

    def _script_command(self, *flags) -> str:
        extra = "".join(f" {flag}" for flag in flags)
        return (f"LAUNCHPAD_INFRA_ID={self.infra_id} LAUNCHPAD_GCP_PROJECT_ID={self.project} "
                f"LAUNCHPAD_REGION={self.region} bash {SCRIPT}{extra}")

    def _access(self, ctx) -> list:
        from api.cloud_providers.gcp import federation

        policy = self.adapter.policy_module()
        number = self.project_number or "<project number>"
        provider = federation.provider_name(number, self.infra_id).rsplit("/", 1)[-1]
        first = self._script_command()
        member = federation.principal(number, self.infra_id)
        deployer = f"{policy.service_account_ids()['deployer']}@{self.project}.iam.gserviceaccount.com"
        items = [
            ("iam.workloadIdentityPoolProvider", provider,
             (f"gcloud iam workload-identity-pools providers delete {provider} --workload-identity-pool launchpad "
              f"--location global --project {self.project} --quiet")),
            ("iam.impersonationBinding", member,
             (f"gcloud iam service-accounts remove-iam-policy-binding {deployer} --member {member} "
              f"--role roles/iam.workloadIdentityUser --project {self.project} --quiet")),
        ]
        if not ctx.scope_siblings:
            items.append(("iam.workloadIdentityPool", "launchpad",
                          f"gcloud iam workload-identity-pools delete launchpad --location global --project {self.project} --quiet"))
            for account in policy.service_account_ids().values():
                email = f"{account}@{self.project}.iam.gserviceaccount.com"
                items.append(("iam.serviceAccount", email,
                              f"gcloud iam service-accounts delete {email} --project {self.project} --quiet"))
            items.append(("iam.customRole", "launchpadGceDeployer",
                          f"gcloud iam roles delete launchpadGceDeployer --project {self.project} --quiet"))
            for bucket in (self.state_bucket, self.adapter.terraform_identity(self.infra)["build_bucket"]):
                items.append(("storage.bucket", f"gs://{bucket}", f"gcloud storage rm --recursive gs://{bucket}"))
        reason = "Launchpad cannot remove its own access; run the command in Cloud Shell as a project Owner"
        return [
            Resource(kind=f"gcp:{kind}", id=name, name=name, location="global", billable=False, usd_per_day=0.0,
                     owner="access", status="manual", reason=reason, manual_commands=(first, command))
            for kind, name, command in items
        ]

    def inventory(self, ctx):
        return [self._resource(f) for f in self._scan(rt.Scan())] + self._access(ctx)

    def destroy(self, ctx):
        """Runtime services first (they hold subnet addresses), then Terraform. A failed Terraform destroy
        is reported as present, not failed: the label sweep that follows removes what it left, and verify
        judges."""
        from api.models.environment import Environment

        services = [self._resource(f) for f in self._scan(rt.Scan(), only="run")]
        outcomes = rt.delete_in_order(ctx, services, self._delete)
        self.adapter.provisioner_for(self.infra.compute_type).destroy(self.infra)
        env = Environment.objects.filter(infrastructure_id=self.infra.id).first()
        failed = env is not None and env.status != "DESTROYED"
        result = Resource(kind="gcp:terraform.destroy", id=self.infra_id, name="terraform destroy", owner="terraform",
                          billable=False, usd_per_day=0.0, status="present" if failed else "deleted",
                          reason=(env.error_message or "")[:300] if failed else "")
        ctx.emit(result)
        return [*outcomes, result]

    def _delete(self, resource: Resource):
        if resource.kind == "gcp:compute.peering":
            self.client.call("POST", resource.id.split("#", 1)[0], body={"name": resource.name})
            return
        if resource.kind == "gcp:sql.instance":
            try:
                self.client.call("PATCH", resource.id, body={"settings": {"deletionProtectionEnabled": False}})
            except (rt.InUse, rt.CloudError):
                pass
        self.client.call("DELETE", resource.id)

    def sweep(self, ctx):
        self.record_chain = True
        try:
            return rt.sweep_until_empty(ctx, lambda: [self._resource(f) for f in self._scan(rt.Scan())], self._delete,
                                        last=lambda r: r.kind == "gcp:storage.objects")
        finally:
            self.record_chain = False

    def verify(self, ctx):
        scan = rt.Scan()
        leftovers = [self._resource(f) for f in self._scan(scan)]
        return VerifyReport(leftovers=leftovers, checked_scopes=scan.checked, unchecked_scopes=scan.unchecked)

    def revoke_access(self, ctx):
        from api.cloud_providers.gcp import federation

        federation.CACHE.forget(self.infra_id)
        manual = self._access(ctx)
        for resource in manual:
            ctx.emit(resource)
        return manual
