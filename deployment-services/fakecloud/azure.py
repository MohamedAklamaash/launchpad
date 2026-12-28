"""A fake Azure control plane: the Entra token endpoint (client secret, or a Launchpad-issued client
assertion checked against the app's federated identity credential and Launchpad's JWKS), Azure Resource
Manager (resource groups and their tags, resources by tag filter, storage accounts and blob containers,
Container Apps and managed environments, AKS user credentials, ACR Tasks runs, Monitor metrics, role
assignments, Resource Graph), and Log Analytics queries. Served under `<url>/<name>` as
`azure/endpoints.json` names them.

Failure switches (`fake.failures`): "subscription_disabled", "subscription_not_found", "quota",
"authorization_failed", "provider_not_registered" answer the way ARM does (`error.code`)."""
import base64
import hashlib
import uuid

import jwt

from fakecloud.http import FakeHttpServer, Response, verify_launchpad_token

FEDERATED_AUDIENCE = "api://AzureADTokenExchange"


def arm_error(status, code, message):
    return Response(status=status, body={"error": {"code": code, "message": message}})


def _lower(resource_id):
    return str(resource_id).lower()


class FakeAzure(FakeHttpServer):
    def __init__(self, *, tenant_id, subscription_id, issuer=None, jwks=None, jwks_provider=None):
        super().__init__()
        self.tenant_id, self.subscription_id = tenant_id, subscription_id
        self.issuer, self._jwks, self._jwks_provider = issuer, jwks, jwks_provider
        self.apps = {}                   # client_id -> {"secret": str|None, "federated": [{"subject", "issuer", "audiences"}]}
        self.resource_groups = {}        # name(lower) -> {"name", "location", "tags", "properties"}
        self.resources = {}              # id(lower) -> resource dict (id, name, type, location, tags, properties)
        self.failures = set()
        self.registered_providers = {"Microsoft.App", "Microsoft.ContainerService", "Microsoft.ContainerRegistry",
                                     "Microsoft.Network", "Microsoft.Storage", "Microsoft.KeyVault",
                                     "Microsoft.DBforPostgreSQL", "Microsoft.DBforMySQL", "Microsoft.Cache",
                                     "Microsoft.OperationalInsights", "Microsoft.ManagedIdentity", "Microsoft.Compute",
                                     "Microsoft.Insights", "Microsoft.Authorization", "Microsoft.Resources"}
        self.tokens = {}                 # access token -> {"client_id", "scope"}
        self.acr_runs = {}               # run id -> run dict
        self.blobs = {}                  # blob path -> bytes
        self.log_rows = []               # [TimeGenerated, Log_s, ContainerAppName_s]
        self.metric_points = []          # [{"timeStamp", "total"}]
        self.deleted = []
        self.deleting = set()            # resource ids that answer 202 then disappear on the next list
        self.issued = 0
        self._routes()

    def jwks(self):
        return self._jwks if self._jwks is not None else self._jwks_provider()

    # ── setup helpers (what create_azure_service_principal.sh would have created) ─────

    def app_registration(self, client_id, *, secret=None, federated_subject=None, issuer=None):
        self.apps[client_id] = {"secret": secret, "federated": []}
        if federated_subject:
            self.apps[client_id]["federated"].append({"subject": federated_subject, "issuer": issuer or self.issuer,
                                                      "audiences": [FEDERATED_AUDIENCE]})
        return self.apps[client_id]

    def resource_group(self, name, *, location="westeurope", tags=None):
        group = {"id": f"/subscriptions/{self.subscription_id}/resourceGroups/{name}", "name": name, "location": location,
                 "tags": dict(tags or {}), "properties": {"provisioningState": "Succeeded"}}
        self.resource_groups[name.lower()] = group
        return group

    def resource(self, group, provider_type, name, *, tags=None, location="westeurope", **properties):
        rid = f"/subscriptions/{self.subscription_id}/resourceGroups/{group}/providers/{provider_type}/{name}"
        item = {"id": rid, "name": name, "type": provider_type, "location": location, "tags": dict(tags or {}),
                "properties": {"provisioningState": "Succeeded", **properties}}
        self.resources[_lower(rid)] = item
        return item

    # ── token endpoint ────────────────────────────────────────────────────────

    def _token_for(self, client_id, scope):
        self.issued += 1
        token = f"eyJ.arm-{self.issued}"
        self.tokens[token] = {"client_id": client_id, "scope": scope}
        return token

    def _check_token(self, request):
        if request.bearer not in self.tokens:
            return arm_error(401, "InvalidAuthenticationToken", "The access token is invalid.")
        return None

    def _subscription_failure(self):
        if "subscription_not_found" in self.failures:
            return arm_error(404, "SubscriptionNotFound", f"The subscription '{self.subscription_id}' could not be found.")
        if "subscription_disabled" in self.failures:
            return arm_error(409, "ReadOnlyDisabledSubscription",
                             f"The subscription '{self.subscription_id}' is disabled and therefore marked as read only. You cannot perform any write actions on this subscription until it is re-enabled.")
        return None

    def _write_failure(self, provider_namespace, action):
        if (failure := self._subscription_failure()):
            return failure
        if "provider_not_registered" in self.failures or provider_namespace not in self.registered_providers:
            return arm_error(409, "MissingSubscriptionRegistration",
                             f"The subscription is not registered to use namespace '{provider_namespace}'. See https://aka.ms/rps-not-found for how to register subscriptions.")
        if "quota" in self.failures:
            return arm_error(400, "QuotaExceeded", "Operation could not be completed as it results in exceeding approved Total Regional Cores quota.")
        if "authorization_failed" in self.failures:
            return arm_error(403, "AuthorizationFailed",
                             f"The client does not have authorization to perform action '{action}' over scope '/subscriptions/{self.subscription_id}' or the scope is invalid.")
        return None

    def _routes(self):
        s = self

        @s.route("POST", r"/login/(?P<tenant>[^/]+)/oauth2/v2.0/token")
        def token(request):
            form = request.form
            if request.group("tenant") != s.tenant_id:
                return 400, {"error": "invalid_request", "error_description": "AADSTS90002: Tenant not found."}
            if form.get("grant_type") != "client_credentials":
                return 400, {"error": "unsupported_grant_type"}
            app = s.apps.get(form.get("client_id") or "")
            if app is None:
                return 401, {"error": "unauthorized_client", "error_description": "AADSTS700016: Application not found in the directory."}
            if form.get("client_assertion"):
                assertion = form["client_assertion"]
                try:
                    unverified = jwt.decode(assertion, options={"verify_signature": False})
                except jwt.PyJWTError:
                    return 401, {"error": "invalid_client", "error_description": "AADSTS700027: The client assertion is malformed."}
                credential = next((c for c in app["federated"]
                                   if c["subject"] == unverified.get("sub") and c["issuer"] == unverified.get("iss")), None)
                if credential is None:
                    return 401, {"error": "invalid_client",
                                 "error_description": "AADSTS70021: No matching federated identity record found for presented assertion."}
                try:
                    verify_launchpad_token(assertion, jwks=s.jwks(), issuer=credential["issuer"], audience=credential["audiences"][0])
                except jwt.PyJWTError as exc:
                    return 401, {"error": "invalid_client", "error_description": f"AADSTS700024: Client assertion is not valid: {exc}"}
            else:
                if not app["secret"] or form.get("client_secret") != app["secret"]:
                    return 401, {"error": "invalid_client", "error_description": "AADSTS7000215: Invalid client secret provided."}
            return 200, {"token_type": "Bearer", "expires_in": 3599, "ext_expires_in": 3599,
                         "access_token": s._token_for(form["client_id"], form.get("scope") or "")}

        subscription = r"/arm/subscriptions/(?P<sub>[^/]+)"

        @s.route("GET", subscription + r"/[rR]esource[gG]roups/(?P<group>[^/]+)")
        def get_group(request):
            if (denied := s._check_token(request)):
                return denied
            if "subscription_not_found" in s.failures:
                return arm_error(404, "SubscriptionNotFound", f"The subscription '{s.subscription_id}' could not be found.")
            group = s.resource_groups.get(request.group("group").lower())
            if group is None or request.group("sub").lower() != s.subscription_id.lower():
                return arm_error(404, "ResourceGroupNotFound", f"Resource group '{request.group('group')}' could not be found.")
            return 200, group

        @s.route("GET", subscription + r"/[rR]esource[gG]roups/(?P<group>[^/]+)/resources")
        def list_group_resources(request):
            if (denied := s._check_token(request)):
                return denied
            if (failure := s._subscription_failure()):
                return failure
            if "authorization_failed" in s.failures:
                return arm_error(403, "AuthorizationFailed", "The client does not have authorization to perform action 'Microsoft.Resources/subscriptions/resourceGroups/resources/read'.")
            prefix = f"/subscriptions/{s.subscription_id}/resourceGroups/{request.group('group')}/providers/".lower()
            items = [r for rid, r in s.resources.items() if rid.startswith(prefix) and r["type"].count("/") == 1]
            flt = request.query.get("$filter") or ""
            if "tagName eq" in flt:
                tag_name = flt.split("tagName eq '", 1)[1].split("'", 1)[0]
                tag_value = flt.split("tagValue eq '", 1)[1].split("'", 1)[0]
                items = [r for r in items if (r.get("tags") or {}).get(tag_name) == tag_value]
            return 200, {"value": items}

        @s.route("GET", subscription + r"/[rR]esource[gG]roups/(?P<group>[^/]+)/providers/(?P<ns>[^/]+)/(?P<type>[^/]+)")
        def list_type_in_group(request):
            if (denied := s._check_token(request)):
                return denied
            if (failure := s._subscription_failure()):
                return failure
            if "authorization_failed" in s.failures:
                return arm_error(403, "AuthorizationFailed", f"The client does not have authorization to perform action '{request.group('ns')}/{request.group('type')}/read'.")
            if request.group("ns") not in s.registered_providers:
                return arm_error(409, "MissingSubscriptionRegistration", f"The subscription is not registered to use namespace '{request.group('ns')}'.")
            prefix = f"/subscriptions/{s.subscription_id}/resourceGroups/{request.group('group')}/providers/{request.group('ns')}/{request.group('type')}/".lower()
            items = [r for rid, r in s.resources.items() if rid.startswith(prefix) and rid[len(prefix):].count("/") == 0]
            return 200, {"value": items}

        resource = subscription + r"/[rR]esource[gG]roups/(?P<group>[^/]+)/providers/(?P<ns>[^/]+)/(?P<rest>.+?)"

        @s.route("POST", resource + r"/listClusterUserCredential")
        def aks_credentials(request):
            if (denied := s._check_token(request)):
                return denied
            rid = request.path[len("/arm"):-len("/listClusterUserCredential")]
            cluster = s.resources.get(_lower(rid))
            if cluster is None:
                return arm_error(404, "ResourceNotFound", f"The Resource '{rid}' was not found.")
            fqdn = cluster["properties"].get("fqdn", "fake-aks.hcp.westeurope.azmk8s.io")
            kubeconfig = f"apiVersion: v1\nclusters:\n- name: aks\n  cluster:\n    server: https://{fqdn}:443\n    certificate-authority-data: {base64.b64encode(b'fake-ca').decode()}\nusers: []\ncontexts: []\n"
            return 200, {"kubeconfigs": [{"name": "clusterUser", "value": base64.b64encode(kubeconfig.encode()).decode()}]}

        @s.route("POST", resource + r"/(?P<verb>stop|start)")
        def app_stop_start(request):
            if (denied := s._check_token(request)):
                return denied
            if (failure := s._write_failure(request.group("ns"), f"{request.group('ns')}/containerApps/{request.group('verb')}/action")):
                return failure
            rid = request.path[len("/arm"):].rsplit("/", 1)[0]
            app = s.resources.get(_lower(rid))
            if app is None:
                return arm_error(404, "ResourceNotFound", f"The Resource '{rid}' was not found.")
            app["properties"]["runningStatus"] = "Running" if request.group("verb") == "start" else "Stopped"
            return 200, app

        acr = subscription + r"/[rR]esource[gG]roups/(?P<group>[^/]+)/providers/Microsoft.ContainerRegistry/registries/(?P<registry>[^/]+)"

        @s.route("POST", acr + r"/listBuildSourceUploadUrl")
        def acr_upload_url(request):
            if (denied := s._check_token(request)):
                return denied
            if (failure := s._write_failure("Microsoft.ContainerRegistry", "Microsoft.ContainerRegistry/registries/listBuildSourceUploadUrl/action")):
                return failure
            blob = f"source/{uuid.uuid4().hex}.tar.gz"
            return 200, {"uploadUrl": f"{s.url}/arm/_blob/{request.group('registry')}/{blob}?sv=fake&sig=fake", "relativePath": blob}

        @s.route("PUT", r"/arm/_blob/(?P<registry>[^/]+)/(?P<blob>.+)")
        def blob_put(request):
            if request.headers.get("x-ms-blob-type") != "BlockBlob":
                return 400, {"error": {"code": "MissingRequiredHeader", "message": "x-ms-blob-type"}}
            s.blobs[f"{request.group('registry')}/{request.group('blob')}"] = request.raw
            return Response(status=201)

        @s.route("POST", acr + r"/scheduleRun")
        def acr_schedule_run(request):
            if (denied := s._check_token(request)):
                return denied
            if (failure := s._write_failure("Microsoft.ContainerRegistry", "Microsoft.ContainerRegistry/registries/scheduleRun/action")):
                return failure
            body = request.json or {}
            if f"{request.group('registry')}/{body.get('sourceLocation')}" not in s.blobs:
                return arm_error(400, "InvalidRequest", "sourceLocation does not exist")
            run_id = f"ca{len(s.acr_runs) + 1}"
            image = (body.get("imageNames") or ["unknown"])[0]
            s.acr_runs[run_id] = {"id": f"{request.path[len('/arm'):-len('/scheduleRun')]}/runs/{run_id}", "name": run_id,
                                  "properties": {"runId": run_id, "status": "Succeeded",
                                                 "outputImages": [{"registry": f"{request.group('registry')}.azurecr.io",
                                                                   "repository": image.split(":")[0], "tag": image.split(":")[-1],
                                                                   "digest": "sha256:" + hashlib.sha256(run_id.encode()).hexdigest()}]}}
            return 200, s.acr_runs[run_id]

        @s.route("GET", acr + r"/runs/(?P<run>[^/]+)")
        def acr_run(request):
            if (denied := s._check_token(request)):
                return denied
            run = s.acr_runs.get(request.group("run"))
            return (200, run) if run else arm_error(404, "ResourceNotFound", "run not found")

        @s.route("POST", acr + r"/runs/(?P<run>[^/]+)/listLogSasUrl")
        def acr_log_url(request):
            if (denied := s._check_token(request)):
                return denied
            if request.group("run") not in s.acr_runs:
                return arm_error(404, "ResourceNotFound", "run not found")
            return 200, {"logLink": f"{s.url}/arm/_logs/{request.group('run')}?sig=fake"}

        @s.route("GET", r"/arm/_logs/(?P<run>[^/]+)")
        def acr_log_blob(request):
            return Response(status=200, text=f"2026/12/29 00:00:00 Step 1/3 : FROM alpine\nrun {request.group('run')} succeeded\n")

        @s.route("POST", acr + r"/runs/(?P<run>[^/]+)/cancel")
        def acr_cancel(request):
            if (denied := s._check_token(request)):
                return denied
            run = s.acr_runs.get(request.group("run"))
            if run is None:
                return arm_error(404, "ResourceNotFound", "run not found")
            run["properties"]["status"] = "Canceled"
            return 200, {}

        @s.route("GET", resource + r"/providers/Microsoft.Insights/metrics")
        def metrics(request):
            if (denied := s._check_token(request)):
                return denied
            return 200, {"value": [{"name": {"value": "Requests"}, "timeseries": [{"data": s.metric_points}]}]}

        @s.route("POST", r"/arm/providers/Microsoft.ResourceGraph/resources")
        def resource_graph(request):
            if (denied := s._check_token(request)):
                return denied
            rows = [{"id": r["id"], "name": r["name"], "type": r["type"], "location": r["location"], "tags": r.get("tags") or {}}
                    for r in s.resources.values()]
            return 200, {"totalRecords": len(rows), "count": len(rows), "data": rows}

        @s.route("GET", subscription + r"/providers/Microsoft.Authorization/roleAssignments")
        def role_assignments(request):
            if (denied := s._check_token(request)):
                return denied
            return 200, {"value": [r for r in s.resources.values() if r["type"] == "Microsoft.Authorization/roleAssignments"]}

        @s.route("GET", resource)
        def get_resource(request):
            if (denied := s._check_token(request)):
                return denied
            if (failure := s._subscription_failure()):
                return failure
            rid = request.path[len("/arm"):]
            item = s.resources.get(_lower(rid))
            if item is None:
                return arm_error(404, "ResourceNotFound", f"The Resource '{rid}' under resource group '{request.group('group')}' was not found.")
            return 200, item

        @s.route("PUT", resource)
        def put_resource(request):
            if (denied := s._check_token(request)):
                return denied
            ns = request.group("ns")
            if (failure := s._write_failure(ns, f"{ns}/{request.group('rest').split('/')[0]}/write")):
                return failure
            rid = request.path[len("/arm"):]
            body = request.json or {}
            parts = request.group("rest").split("/")
            provider_type = f"{ns}/{'/'.join(parts[0::2])}"
            existing = s.resources.get(_lower(rid))
            item = existing or {"id": rid, "name": parts[-1], "type": provider_type, "location": body.get("location", "westeurope"),
                                "tags": {}, "properties": {}}
            item["tags"] = body.get("tags", item.get("tags") or {})
            item["location"] = body.get("location", item["location"])
            for key in ("identity", "sku", "kind"):
                if key in body:
                    item[key] = body[key]
            item["properties"] = {**item["properties"], **(body.get("properties") or {}), "provisioningState": "Succeeded"}
            if provider_type == "Microsoft.App/containerApps":
                generation = int(item["properties"].get("_generation", 0)) + 1
                item["properties"]["_generation"] = generation
                item["properties"]["latestRevisionName"] = f"{item['name']}--rev{generation}"
                env = str(item["properties"].get("managedEnvironmentId", "")).rsplit("/", 1)[-1] or "env"
                item["properties"].setdefault("configuration", {}).setdefault("ingress", {})["fqdn"] = \
                    f"{item['name']}.{hashlib.sha256(env.encode()).hexdigest()[:8]}.{item['location']}.azurecontainerapps.io"
                item["properties"]["runningStatus"] = "Running"
            s.resources[_lower(rid)] = item
            return (200 if existing else 201), item

        @s.route("PATCH", resource)
        def patch_resource(request):
            if (denied := s._check_token(request)):
                return denied
            ns = request.group("ns")
            if (failure := s._write_failure(ns, f"{ns}/{request.group('rest').split('/')[0]}/write")):
                return failure
            rid = request.path[len("/arm"):]
            item = s.resources.get(_lower(rid))
            if item is None:
                return arm_error(404, "ResourceNotFound", f"The Resource '{rid}' was not found.")
            body = request.json or {}
            props = body.get("properties") or {}
            ingress = (props.get("configuration") or {}).get("ingress") or {}
            if "traffic" in ingress:
                item["properties"].setdefault("configuration", {}).setdefault("ingress", {})["traffic"] = ingress["traffic"]
            if "customDomains" in ingress:
                item["properties"].setdefault("configuration", {}).setdefault("ingress", {})["customDomains"] = ingress["customDomains"]
                item["properties"]["customDomainVerificationId"] = "FAKEVERIFY" + hashlib.sha256(rid.encode()).hexdigest()[:16].upper()
            if "tags" in body:
                item["tags"] = body["tags"]
            item["properties"]["provisioningState"] = "Succeeded"
            return 200, item

        @s.route("DELETE", resource)
        def delete_resource(request):
            if (denied := s._check_token(request)):
                return denied
            ns = request.group("ns")
            if (failure := s._write_failure(ns, f"{ns}/{request.group('rest').split('/')[0]}/delete")):
                return failure
            rid = request.path[len("/arm"):]
            item = s.resources.pop(_lower(rid), None)
            if item is None:
                return arm_error(404, "ResourceNotFound", f"The Resource '{rid}' was not found.")
            s.deleted.append((item["type"], rid))
            return Response(status=202)

        @s.route("POST", r"/loganalytics/v1/workspaces/(?P<workspace>[^/]+)/query")
        def log_query(request):
            if (denied := s._check_token(request)):
                return denied
            query = (request.json or {}).get("query") or ""
            app = query.split("ContainerAppName_s == '", 1)[1].split("'", 1)[0] if "ContainerAppName_s == '" in query else None
            rows = [[r[0], r[1]] for r in s.log_rows if app is None or r[2] == app]
            rows.sort(reverse=True)
            return 200, {"tables": [{"name": "PrimaryResult", "columns": [{"name": "TimeGenerated", "type": "datetime"},
                                                                            {"name": "Log_s", "type": "string"}], "rows": rows}]}
