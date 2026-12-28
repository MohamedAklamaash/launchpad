"""Azure TeardownPort: everything Launchpad created for one infrastructure lives in its resource group.

Launchpad's custom role is scoped to that group, so it can delete what is inside (resources tagged
launchpad-infra=<id>, the runtime's Container Apps, the untagged Terraform state account) but not the
group itself, the AKS node group (MC_...), the app registration, the custom role or its assignment, and
it cannot purge a soft-deleted Key Vault (a subscription-scope action). Those come back as manual or
retained steps for delete_azure_launchpad.sh, which the customer runs with their own identity.

Mock-verified only: never run against a real subscription (real Azure runs are on hold).
"""
from pathlib import Path

from api.cloud_providers import rest_teardown as rt
from api.cloud_providers.azure.state_backend import arm_url
from api.cloud_providers.teardown import Resource, TeardownPort, VerifyReport
from shared.tag_contract import INFRA, tag_key

COSTS_DIR = str(Path(__file__).resolve().parent)
SCRIPT = "delete_azure_launchpad.sh"

GROUP_API = "2021-04-01"
SOFT_DELETE_DAYS = 7

# ARM needs an api-version per resource type. Lower-case type -> (api-version, extra query).
API_VERSIONS = {
    "microsoft.app/containerapps": ("2024-03-01", {}),
    "microsoft.app/managedenvironments": ("2024-03-01", {}),
    "microsoft.containerservice/managedclusters": ("2024-05-01", {}),
    "microsoft.compute/virtualmachines": ("2024-07-01", {}),
    "microsoft.compute/virtualmachines/extensions": ("2024-07-01", {}),
    "microsoft.compute/disks": ("2024-03-02", {}),
    "microsoft.network/networkinterfaces": ("2024-05-01", {}),
    "microsoft.network/publicipaddresses": ("2024-05-01", {}),
    "microsoft.network/networksecuritygroups": ("2024-05-01", {}),
    "microsoft.network/virtualnetworks": ("2024-05-01", {}),
    "microsoft.network/privateendpoints": ("2024-05-01", {}),
    "microsoft.network/loadbalancers": ("2024-05-01", {}),
    "microsoft.network/natgateways": ("2024-05-01", {}),
    "microsoft.network/privatednszones": ("2020-06-01", {}),
    "microsoft.network/privatednszones/virtualnetworklinks": ("2020-06-01", {}),
    "microsoft.dbforpostgresql/flexibleservers": ("2022-12-01", {}),
    "microsoft.dbformysql/flexibleservers": ("2023-12-30", {}),
    "microsoft.cache/redis": ("2024-03-01", {}),
    "microsoft.containerregistry/registries": ("2023-07-01", {}),
    "microsoft.keyvault/vaults": ("2023-07-01", {}),
    "microsoft.operationalinsights/workspaces": ("2023-09-01", {"force": "true"}),
    "microsoft.managedidentity/userassignedidentities": ("2023-01-31", {}),
    "microsoft.storage/storageaccounts": ("2023-05-01", {}),
}

# Deletion order: what uses a thing comes before the thing. Unlisted types go in the middle.
ORDER = [
    "microsoft.app/containerapps", "microsoft.containerservice/managedclusters", "microsoft.app/managedenvironments",
    "microsoft.compute/virtualmachines", "microsoft.compute/disks", "microsoft.network/networkinterfaces",
    "microsoft.dbforpostgresql/flexibleservers", "microsoft.dbformysql/flexibleservers", "microsoft.cache/redis",
    "microsoft.network/privateendpoints", "microsoft.network/privatednszones/virtualnetworklinks", None,
    "microsoft.network/privatednszones", "microsoft.network/loadbalancers", "microsoft.network/natgateways",
    "microsoft.network/publicipaddresses", "microsoft.network/networksecuritygroups",
    "microsoft.network/virtualnetworks", "microsoft.containerregistry/registries", "microsoft.keyvault/vaults",
    "microsoft.operationalinsights/workspaces", "microsoft.managedidentity/userassignedidentities",
    "microsoft.storage/storageaccounts",
]


def _rank(arm_type: str) -> int:
    lower = arm_type.lower()
    return ORDER.index(lower) if lower in ORDER else ORDER.index(None)


class AzureTeardown(TeardownPort):
    def __init__(self, adapter, infra, *, session=None):
        from api.cloud_providers.terraform_layout import resource_name

        self.adapter = adapter
        self.infra = infra
        self.infra_id = str(infra.id)
        self.subscription = adapter.normalize_code(infra.code)
        self.group = adapter.terraform_scope(infra)
        self.group_url = f"{arm_url()}/subscriptions/{self.subscription}/resourceGroups/{self.group}"
        self.name = resource_name(infra.id)
        self.vault = f"{self.name}-kv"
        self.state_account = adapter.terraform_identity(infra)["state_account"]
        self.label_key = tag_key(adapter.provider_id, INFRA)
        self._session = session
        self._client = None

    @property
    def client(self):
        if self._client is None:
            self._client = rt.RestClient(rt.unavailable_on_failure(lambda: self.adapter.runtime_token(self.infra, "arm")),
                                         self._session)
        return self._client

    def _pages(self, url, params):
        while url:
            page = self.client.call("GET", url, params=params)
            yield from page.get("value") or []
            url, params = page.get("nextLink"), None

    def _tagged(self):
        params = {"api-version": GROUP_API, "$filter": f"tagName eq '{self.label_key}' and tagValue eq '{self.infra_id}'"}
        return [r for r in self._pages(f"{self.group_url}/resources", params)
                if (r.get("tags") or {}).get(self.label_key) == self.infra_id]

    def _state_account(self):
        url = f"{self.group_url}/providers/Microsoft.Storage/storageAccounts/{self.state_account}"
        account = self.client.call("GET", url, params={"api-version": API_VERSIONS["microsoft.storage/storageaccounts"][0]})
        return [account]

    def _node_groups(self, clusters):
        groups = []
        for cluster in clusters:
            url = f"{arm_url()}{cluster['id']}"
            details = self.client.call("GET", url, params={"api-version": API_VERSIONS[cluster["type"].lower()][0]})
            node = (details.get("properties") or {}).get("nodeResourceGroup")
            if node:
                groups.append(node)
        return groups

    def _scan(self, scan, ctx):
        """The state account is shared by every infrastructure in the group: it goes only with the last one."""
        resources = scan.run("resource group", self._tagged)
        if not ctx.scope_siblings:
            known = {r["id"].lower() for r in resources}
            resources += [a for a in scan.run("state account", self._state_account) if a["id"].lower() not in known]
        return sorted(resources, key=lambda r: _rank(r["type"]))

    def _is_state(self, resource: Resource) -> bool:
        return resource.kind.lower() == "azure:microsoft.storage/storageaccounts" and resource.name == self.state_account

    def _resource(self, item, owner="terraform") -> Resource:
        arm_type = item["type"]
        return rt.priced(
            rt.costs(COSTS_DIR), arm_type.lower(), kind=f"azure:{arm_type}", id=item["id"], name=item.get("name", ""),
            location=item.get("location", ""), owner=owner,
            manual_commands=(self._script_command(), f"az resource delete --ids {item['id']}"),
        )

    def _script_command(self) -> str:
        return (f"LAUNCHPAD_INFRA_ID={self.infra_id} LAUNCHPAD_AZURE_SUBSCRIPTION_ID={self.subscription} "
                f"LAUNCHPAD_RESOURCE_GROUP={self.group} bash {SCRIPT}")

    def _delete(self, resource: Resource):
        arm_type = resource.kind.split(":", 1)[1].lower()
        if arm_type not in API_VERSIONS:
            raise rt.CloudError(f"no api-version known for {arm_type}; delete it with az")
        version, extra = API_VERSIONS[arm_type]
        self.client.call("DELETE", f"{arm_url()}{resource.id}", params={"api-version": version, **extra})

    def _soft_deleted(self, live=()) -> list:
        """The Key Vault goes to soft delete for SOFT_DELETE_DAYS (free; the name stays reserved).
        Purging needs a subscription-scope action Launchpad does not have, so it is retained, not blocking."""
        live_names = {r.get("name") for r in live}
        record = [e for e in (self.infra.metadata or {}).get("teardown_soft_deleted") or [] if e["name"] not in live_names]
        return [Resource(
            kind="azure:Microsoft.KeyVault/deletedVaults", id=entry["name"], name=entry["name"],
            location=entry.get("location", ""), billable=False, usd_per_day=0.0, owner="terraform", status="retained",
            reason=f"soft-deleted Key Vault, free, purged automatically after {SOFT_DELETE_DAYS} days",
            manual_commands=(self._script_command(), f"az keyvault purge --name {entry['name']} --location {entry.get('location', '')}"),
        ) for entry in record]

    def _record_soft_deleted(self, found):
        vaults = [{"name": r["name"], "location": r.get("location", "")} for r in found
                  if r["type"].lower() == "microsoft.keyvault/vaults"]
        if not vaults:
            return
        from api.models.infrastructure import Infrastructure

        metadata = dict(self.infra.metadata or {})
        known = {v["name"] for v in metadata.get("teardown_soft_deleted") or []}
        metadata["teardown_soft_deleted"] = [*(metadata.get("teardown_soft_deleted") or []),
                                             *(v for v in vaults if v["name"] not in known)]
        Infrastructure.objects.filter(id=self.infra.id).update(metadata=metadata)
        self.infra.metadata = metadata

    def _record_node_groups(self, found):
        clusters = [r for r in found if r["type"].lower() == "microsoft.containerservice/managedclusters"]
        from api.models.infrastructure import Infrastructure

        metadata = dict(self.infra.metadata or {})
        try:
            groups = self._node_groups(clusters)
        except (rt.NotFound, rt.CloudError, rt.InUse):
            metadata["teardown_node_groups_unknown"] = True
            groups = []
        if not groups and not metadata.get("teardown_node_groups_unknown"):
            return
        metadata["teardown_node_groups"] = sorted({*(metadata.get("teardown_node_groups") or []), *groups})
        Infrastructure.objects.filter(id=self.infra.id).update(metadata=metadata)
        self.infra.metadata = metadata

    def _node_group_leftovers(self, scan) -> list:
        leftovers = []
        if (self.infra.metadata or {}).get("teardown_node_groups_unknown"):
            scan.unchecked.append("AKS node group: its name could not be read before the cluster was deleted; "
                                  f"run {SCRIPT} --verify")
        for group in (self.infra.metadata or {}).get("teardown_node_groups") or []:
            url = f"{arm_url()}/subscriptions/{self.subscription}/resourceGroups/{group}"

            def read(url=url):
                body = self.client.call("GET", url, params={"api-version": GROUP_API})
                # A group Azure is still deleting goes on its own; it is not a leftover.
                deleting = (body.get("properties") or {}).get("provisioningState") == "Deleting"
                return [] if deleting else [body]

            for _ in scan.run(f"node group {group}", read):
                leftovers.append(Resource(
                    kind="azure:Microsoft.Resources/resourceGroups", id=f"/subscriptions/{self.subscription}/resourceGroups/{group}",
                    name=group, billable=True, usd_per_day=None, owner="sweep", status="manual",
                    reason="the AKS node group outlived its cluster; Launchpad's role cannot delete it",
                    manual_commands=(self._script_command(), f"az group delete --name {group} --yes"),
                ))
        return leftovers

    def inventory(self, ctx):
        scan = rt.Scan()
        found = self._scan(scan, ctx)
        return [*(self._resource(r) for r in found), *self._soft_deleted(found), *self._access(ctx)]

    def destroy(self, ctx):
        """Runtime Container Apps first (they keep the environment alive), then Terraform. A failed
        Terraform destroy is reported, not raised: the tag sweep that follows removes what it left."""
        from api.models.environment import Environment

        scan = rt.Scan()
        found = self._scan(scan, ctx)
        self._record_soft_deleted(found)
        self._record_node_groups(found)
        apps = [self._resource(r, owner="sweep") for r in found if r["type"].lower() == "microsoft.app/containerapps"]
        outcomes = rt.delete_in_order(ctx, apps, self._delete)
        self.adapter.provisioner_for(self.infra.compute_type).destroy(self.infra)
        env = Environment.objects.filter(infrastructure_id=self.infra.id).first()
        failed = env is not None and env.status != "DESTROYED"
        result = Resource(kind="azure:terraform.destroy", id=self.infra_id, name="terraform destroy", owner="terraform",
                          billable=False, usd_per_day=0.0, status="present" if failed else "deleted",
                          reason=(env.error_message or "")[:300] if failed else "")
        ctx.emit(result)
        return [*outcomes, result]

    def sweep(self, ctx):
        def scan():
            found = self._scan(rt.Scan(), ctx)
            self._record_soft_deleted(found)
            self._record_node_groups(found)
            return [self._resource(r) for r in found]

        return rt.sweep_until_empty(ctx, scan, self._delete, last=self._is_state)

    def verify(self, ctx):
        scan = rt.Scan()
        found = self._scan(scan, ctx)
        leftovers = [self._resource(r) for r in found]
        leftovers += self._node_group_leftovers(scan)
        leftovers += self._soft_deleted(found)
        return VerifyReport(leftovers=leftovers, checked_scopes=scan.checked, unchecked_scopes=scan.unchecked)

    def _access(self, ctx) -> list:
        identity = self.infra.provider_identity if isinstance(self.infra.provider_identity, dict) else {}
        mode = self.adapter.trust_mode(self.infra)
        role = f"Launchpad Deployer {self.group} {self.subscription[:8]}"
        scope = f"/subscriptions/{self.subscription}/resourceGroups/{self.group}"
        items = []
        if mode == "consent":
            items.append(("Microsoft.Resources/tags", f"launchpad-infra-{self.infra_id}",
                          f"az tag update --resource-id {scope} --operation Delete --tags launchpad-infra-{self.infra_id}"))
        if not ctx.scope_siblings:
            # The role, its assignment, the app registration and the group serve every infrastructure in
            # the group, so they go only with the last one.
            items += [
                ("Microsoft.Authorization/roleAssignments", f"{role} on {self.group}",
                 f'az role assignment delete --role "{role}" --scope {scope}'),
                ("Microsoft.Authorization/roleDefinitions", role,
                 f'az role definition delete --name "{role}" --scope {scope}'),
            ]
            if mode != "consent":
                client = identity.get("client_id") or f"launchpad-{self.group}"
                items.append(("Microsoft.Graph/applications", f"launchpad-{self.group}", f"az ad app delete --id {client}"))
            items.append(("Microsoft.Resources/resourceGroups", self.group,
                          f"az group delete --name {self.group} --yes   # only if the setup script created it"))
        reason = "Launchpad's role cannot remove its own access; run the command in Cloud Shell as an Owner"
        return [Resource(kind=f"azure:{kind}", id=name, name=name, billable=False, usd_per_day=0.0, owner="access",
                         status="manual", reason=reason, manual_commands=(self._script_command(), command))
                for kind, name, command in items]

    def revoke_access(self, ctx):
        manual = self._access(ctx)
        for resource in manual:
            ctx.emit(resource)
        return manual
