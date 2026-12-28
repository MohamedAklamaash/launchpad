"""A fake Google Cloud control plane: STS token exchange and IAM Credentials impersonation (tokens
verified against Launchpad's JWKS), the IAM workload identity pool, Cloud Storage buckets and objects,
Cloud Run Admin v2 with long-running operations, Cloud Logging, Cloud Monitoring, Cloud Build, GKE,
Compute, Cloud SQL, Memorystore, Artifact Registry, Secret Manager, Resource Manager and Service Usage
reads. Every service lives under `<url>/<name>` as `gcp/endpoints.json` names it.

Failure switches (`fake.failures`): "billing_disabled", "service_disabled", "quota", "permission_denied"
make the write APIs answer the way Google does, with an ErrorInfo reason in `error.details`."""
import hashlib
import json
import re
import time
import uuid
from urllib.parse import unquote

import jwt

from fakecloud.http import FakeHttpServer, Response, verify_launchpad_token

TOKEN_EXCHANGE = "urn:ietf:params:oauth:grant-type:token-exchange"
COLLECTIONS = {"networks", "subnetworks", "firewalls", "routers", "addresses", "forwardingRules", "instances",
               "networkEndpointGroups", "services", "clusters", "repositories", "secrets", "operations",
               "targetHttpProxies", "targetHttpsProxies", "urlMaps", "backendServices", "healthChecks", "builds"}
_CONDITION = re.compile(r"assertion\.sub == '(infra:[0-9a-f-]{36})'")


def google_error(status, code, message, *, reason=None, domain="googleapis.com"):
    error = {"code": status, "message": message, "status": code}
    if reason:
        error["details"] = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason, "domain": domain}]
    return Response(status=status, body={"error": error})


class FakeGcp(FakeHttpServer):
    def __init__(self, *, project_id, project_number, issuer=None, jwks=None, jwks_provider=None):
        super().__init__()
        self.project_id, self.project_number = project_id, str(project_number)
        self.issuer, self._jwks, self._jwks_provider = issuer, jwks, jwks_provider
        self.billing_enabled = True
        self.enabled_apis = {"run.googleapis.com", "compute.googleapis.com", "container.googleapis.com",
                             "sqladmin.googleapis.com", "redis.googleapis.com", "artifactregistry.googleapis.com",
                             "secretmanager.googleapis.com", "cloudbuild.googleapis.com", "logging.googleapis.com",
                             "monitoring.googleapis.com", "iam.googleapis.com", "sts.googleapis.com",
                             "iamcredentials.googleapis.com", "storage.googleapis.com"}
        self.failures = set()            # billing_disabled | service_disabled | quota | permission_denied
        self.providers = []              # workload identity pool providers, Google's shape
        self.service_accounts = set()    # emails that may be impersonated by a federated principal
        self.buckets = {}                # name -> projectNumber
        self.objects = {}                # (bucket, name) -> {"generation": int, "data": bytes}
        self.run_services = {}           # full name -> service dict
        self.operations = {}             # full name -> operation dict
        self.log_entries = []            # {"timestamp", "textPayload", "resource": {...}}
        self.time_series = []            # points for monitoring
        self.builds = {}                 # id -> build dict
        self.collections = {}            # list URL path -> {"key": str, "items": [dict]}
        self.items = {}                  # item URL path -> dict (compute, gke, sql, ...)
        self.federated_tokens = {}       # token -> principal subject
        self.access_tokens = {}          # token -> service account email
        self.deleted = []                # (kind, path) in order
        self.issued = 0
        self._routes()

    # ── helpers ───────────────────────────────────────────────────────────────

    def jwks(self):
        return self._jwks if self._jwks is not None else self._jwks_provider()

    def pool_provider(self, infra_id, *, condition=None, issuer=None, audiences=None, **extra):
        """Register what create_gcp_service_account.sh creates for one infrastructure."""
        digest = hashlib.sha256(str(infra_id).encode()).hexdigest()[:24]
        name = (f"projects/{self.project_number}/locations/global/workloadIdentityPools/launchpad/providers/lp-{digest}")
        provider = {
            "name": name, "state": "ACTIVE", "attributeMapping": {"google.subject": "assertion.sub"},
            "attributeCondition": condition if condition is not None else f"assertion.sub == 'infra:{infra_id}'",
            "oidc": {"issuerUri": issuer or self.issuer,
                     "allowedAudiences": [f"//iam.googleapis.com/{name}"] if audiences is None else audiences},
            **extra,
        }
        self.providers.append(provider)
        return provider

    def add_item(self, list_path, item_path, item, key="items"):
        self.collections.setdefault(list_path, {"key": key, "items": []})["items"].append(item_path)
        self.items[item_path] = item
        return item_path

    def _check_deployer(self, request):
        token = request.bearer
        if token not in self.access_tokens:
            return google_error(401, "UNAUTHENTICATED", "Request had invalid authentication credentials.", reason="ACCESS_TOKEN_TYPE_UNSUPPORTED")
        return None

    def _write_failure(self, api, permission):
        if "billing_disabled" in self.failures or not self.billing_enabled:
            return google_error(403, "PERMISSION_DENIED",
                                f"Billing account for project '{self.project_number}' is not found. Billing must be enabled for activation of service(s) '{api}' to proceed.",
                                reason="BILLING_DISABLED")
        if "service_disabled" in self.failures or api not in self.enabled_apis:
            return google_error(403, "PERMISSION_DENIED",
                                f"{api} has not been used in project {self.project_number} before or it is disabled.",
                                reason="SERVICE_DISABLED")
        if "quota" in self.failures:
            return google_error(429, "RESOURCE_EXHAUSTED", f"Quota exceeded for quota metric '{api}/write_requests'.",
                                reason="RATE_LIMIT_EXCEEDED")
        if "permission_denied" in self.failures:
            return google_error(403, "PERMISSION_DENIED",
                                f"Permission '{permission}' denied on resource (or it may not exist).", reason="IAM_PERMISSION_DENIED")
        return None

    def _operation(self, name_prefix, response):
        name = f"{name_prefix}/operations/{uuid.uuid4().hex[:12]}"
        self.operations[name] = {"name": name, "done": True, "response": response}
        return self.operations[name]

    # ── routes ────────────────────────────────────────────────────────────────

    def _routes(self):
        s = self

        @s.route("POST", r"/sts/v1/token")
        def sts(request):
            body = request.json if request.headers.get("content-type", "").startswith("application/json") else request.form
            body = body or {}
            grant = body.get("grantType") or body.get("grant_type")
            if grant != TOKEN_EXCHANGE:
                return 400, {"error": "unsupported_grant_type"}
            if body.get("subjectTokenType") == "urn:ietf:params:oauth:token-type:jwt":
                audience = body.get("audience") or ""
                provider = next((p for p in s.providers if f"//iam.googleapis.com/{p['name']}" == audience), None)
                if provider is None or provider.get("disabled") or provider.get("state") != "ACTIVE":
                    return 400, {"error": "invalid_target", "error_description": "The target service indicated by the audience parameters is invalid."}
                try:
                    claims = verify_launchpad_token(body.get("subjectToken") or "", jwks=s.jwks(), issuer=provider["oidc"]["issuerUri"], audience=audience)
                except jwt.PyJWTError as exc:
                    return 400, {"error": "invalid_grant", "error_description": f"The subject token is invalid: {exc}"}
                pinned = _CONDITION.fullmatch(provider.get("attributeCondition") or "")
                if provider.get("attributeCondition") and (pinned is None or pinned.group(1) != claims.get("sub")):
                    return 403, {"error": "unauthorized_client", "error_description": "The given credential is rejected by the attribute condition."}
                s.issued += 1
                token = f"ya29.federated-{s.issued}"
                s.federated_tokens[token] = claims["sub"]
                return 200, {"access_token": token, "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
                             "token_type": "Bearer", "expires_in": 3599}
            # Downscoping with a Credential Access Boundary (the build upload token).
            subject = body.get("subject_token") or body.get("subjectToken")
            if subject not in s.access_tokens:
                return 400, {"error": "invalid_grant", "error_description": "Invalid subject token."}
            try:
                json.loads(body.get("options") or "{}")["accessBoundary"]["accessBoundaryRules"]
            except (ValueError, KeyError, TypeError):
                return 400, {"error": "invalid_request", "error_description": "options must carry an accessBoundary"}
            s.issued += 1
            token = f"ya29.downscoped-{s.issued}"
            s.access_tokens[token] = s.access_tokens[subject]
            return 200, {"access_token": token, "issued_token_type": "urn:ietf:params:oauth:token-type:access_token",
                         "token_type": "Bearer", "expires_in": 3599}

        @s.route("POST", r"/iamcredentials/v1/projects/-/serviceAccounts/(?P<email>[^/:]+):generateAccessToken")
        def impersonate(request):
            principal = s.federated_tokens.get(request.bearer or "")
            if principal is None:
                return google_error(401, "UNAUTHENTICATED", "Request had invalid authentication credentials.")
            email = request.group("email")
            if email not in s.service_accounts:
                return google_error(403, "PERMISSION_DENIED",
                                    "Permission 'iam.serviceAccounts.getAccessToken' denied on resource (or it may not exist).",
                                    reason="IAM_PERMISSION_DENIED")
            s.issued += 1
            token = f"ya29.deployer-{s.issued}"
            s.access_tokens[token] = email
            return 200, {"accessToken": token, "expireTime": "2099-01-01T00:00:00Z"}

        @s.route("GET", r"/iam/v1/projects/(?P<number>\d+)/locations/global/workloadIdentityPools/(?P<pool>[^/]+)/providers")
        def list_providers(request):
            if (denied := s._check_deployer(request)):
                return denied
            if request.group("number") != s.project_number:
                return google_error(404, "NOT_FOUND", "Requested entity was not found.")
            size = int(request.query.get("pageSize") or 100)
            start = int(request.query.get("pageToken") or 0)
            page = {"workloadIdentityPoolProviders": s.providers[start:start + size]}
            if start + size < len(s.providers):
                page["nextPageToken"] = str(start + size)
            return 200, page

        @s.route("GET", r"/storage/storage/v1/b/(?P<bucket>[^/]+)")
        def get_bucket(request):
            if (denied := s._check_deployer(request)):
                return denied
            bucket = request.group("bucket")
            if bucket not in s.buckets:
                return google_error(404, "NOT_FOUND", "The specified bucket does not exist.")
            return 200, {"name": bucket, "projectNumber": s.buckets[bucket], "location": "US"}

        @s.route("GET", r"/storage/storage/v1/b/(?P<bucket>[^/]+)/o")
        def list_objects(request):
            if (denied := s._check_deployer(request)):
                return denied
            bucket, prefix = request.group("bucket"), request.query.get("prefix") or ""
            items = [{"name": name, "generation": str(meta["generation"]), "bucket": bucket, "size": str(len(meta["data"]))}
                     for (b, name), meta in s.objects.items() if b == bucket and name.startswith(prefix)]
            return 200, {"items": items}

        @s.route("DELETE", r"/storage/storage/v1/b/(?P<bucket>[^/]+)/o/(?P<name>.+)")
        def delete_object(request):
            if (denied := s._check_deployer(request)):
                return denied
            key = (request.group("bucket"), unquote(request.group("name")))
            if key not in s.objects:
                return google_error(404, "NOT_FOUND", "No such object.")
            del s.objects[key]
            s.deleted.append(("storage.object", request.path))
            return Response(status=204)

        @s.route("POST", r"/storage/upload/storage/v1/b/(?P<bucket>[^/]+)/o")
        def upload_object(request):
            if request.bearer not in s.access_tokens:
                return google_error(401, "UNAUTHENTICATED", "Invalid Credentials.")
            if not request.bearer.startswith("ya29.downscoped-"):
                return google_error(403, "PERMISSION_DENIED", "the upload must use the downscoped token", reason="IAM_PERMISSION_DENIED")
            name = request.query.get("name") or ""
            s.objects[(request.group("bucket"), name)] = {"generation": int(time.time() * 1000), "data": request.raw}
            return 200, {"name": name, "bucket": request.group("bucket"), "size": str(len(request.raw))}

        run_service = r"/run/v2/projects/(?P<project>[^/]+)/locations/(?P<region>[^/]+)/services/(?P<service>[^/:]+)"

        @s.route("PATCH", run_service)
        def run_patch(request):
            if (denied := s._check_deployer(request)):
                return denied
            if (failure := s._write_failure("run.googleapis.com", "run.services.update")):
                return failure
            name = f"projects/{request.group('project')}/locations/{request.group('region')}/services/{request.group('service')}"
            body = request.json or {}
            existing = s.run_services.get(name)
            if existing is None and request.query.get("allowMissing") != "true":
                return google_error(404, "NOT_FOUND", f"Resource '{name}' of kind 'SERVICE' not found.")
            service = existing or {"name": name, "uri": f"https://{request.group('service')}-{hashlib.sha256(name.encode()).hexdigest()[:10]}-uc.a.run.app",
                                   "generation": 0, "traffic": []}
            service["generation"] += 1
            for key, value in body.items():
                if key != "name":
                    service[key] = value
            if "template" in body or existing is None:
                service["latestReadyRevision"] = f"{name}/revisions/{request.group('service')}-{service['generation']:05d}-abc"
                service["latestCreatedRevision"] = service["latestReadyRevision"]
                if "traffic" not in body:
                    service["traffic"] = [{"type": "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST", "percent": 100,
                                           "revision": service["latestReadyRevision"].rsplit("/", 1)[-1]}]
            if "traffic" in body:
                service["traffic"] = body["traffic"]
            service["terminalCondition"] = {"type": "Ready", "state": "CONDITION_SUCCEEDED"}
            s.run_services[name] = service
            s.add_item(f"/run/v2/projects/{request.group('project')}/locations/{request.group('region')}/services", f"/run/v2/{name}", service, key="services") \
                if f"/run/v2/{name}" not in s.items else None
            return 200, s._operation(f"projects/{request.group('project')}/locations/{request.group('region')}", service)

        @s.route("POST", run_service + r":setIamPolicy")
        def run_set_iam(request):
            if (denied := s._check_deployer(request)):
                return denied
            if (failure := s._write_failure("run.googleapis.com", "run.services.setIamPolicy")):
                return failure
            policy = (request.json or {}).get("policy") or {}
            return 200, {**policy, "etag": "BwX", "version": 1}

        @s.route("DELETE", run_service)
        def run_delete(request):
            if (denied := s._check_deployer(request)):
                return denied
            name = f"projects/{request.group('project')}/locations/{request.group('region')}/services/{request.group('service')}"
            if name not in s.run_services:
                return google_error(404, "NOT_FOUND", f"Resource '{name}' of kind 'SERVICE' not found.")
            service = s.run_services.pop(name)
            s.items.pop(f"/run/v2/{name}", None)
            s.deleted.append(("run.service", name))
            return 200, s._operation(f"projects/{request.group('project')}/locations/{request.group('region')}", service)

        @s.route("GET", r"/run/v2/(?P<name>projects/[^/]+/locations/[^/]+/operations/[^/]+)")
        def run_operation(request):
            if (denied := s._check_deployer(request)):
                return denied
            operation = s.operations.get(request.group("name"))
            return (200, operation) if operation else google_error(404, "NOT_FOUND", "operation not found")

        @s.route("POST", r"/logging/v2/entries:list")
        def logs(request):
            if (denied := s._check_deployer(request)):
                return denied
            body = request.json or {}
            # resource.type="..." AND resource.labels.<key>="..." (the only filter shapes Launchpad renders).
            wanted = re.findall(r'([\w.]+)="([^"]+)"', body.get("filter", ""))
            entries = [e for e in s.log_entries
                       if all(e.get("labels", {}).get(k.rsplit(".", 1)[-1]) == v for k, v in wanted if not k.endswith("type"))]
            if body.get("orderBy", "").endswith("desc"):
                entries = list(reversed(entries))
            return 200, {"entries": entries[: int(body.get("pageSize") or 50)]}

        @s.route("GET", r"/monitoring/v3/projects/(?P<project>[^/]+)/timeSeries")
        def metrics(request):
            if (denied := s._check_deployer(request)):
                return denied
            return 200, {"timeSeries": [{"metric": {"type": "run.googleapis.com/request_count"}, "points": s.time_series}]} if s.time_series else {}

        @s.route("POST", r"/run_regional/apis/domains.cloudrun.com/v1/namespaces/(?P<project>[^/]+)/domainmappings")
        def domain_mapping(request):
            if (denied := s._check_deployer(request)):
                return denied
            if (failure := s._write_failure("run.googleapis.com", "run.domainmappings.create")):
                return failure
            domain = ((request.json or {}).get("metadata") or {}).get("name") or "app.example.com"
            return 200, {"metadata": {"name": domain}, "status": {"resourceRecords": [{"type": "CNAME", "name": domain, "rrdata": "ghs.googlehosted.com."}]}}

        builds = r"/cloudbuild/v1/projects/(?P<project>[^/]+)/locations/(?P<region>[^/]+)/builds"

        @s.route("POST", builds)
        def build_start(request):
            if (denied := s._check_deployer(request)):
                return denied
            if (failure := s._write_failure("cloudbuild.googleapis.com", "cloudbuild.builds.create")):
                return failure
            body = request.json or {}
            source = ((body.get("source") or {}).get("storageSource") or {})
            if (source.get("bucket"), source.get("object")) not in s.objects:
                return google_error(400, "INVALID_ARGUMENT", "source object does not exist")
            build_id = str(uuid.uuid4())
            image = (body.get("images") or ["unknown"])[0]
            s.builds[build_id] = {"id": build_id, "status": "SUCCESS", "images": body.get("images"),
                                  "results": {"images": [{"name": image, "digest": "sha256:" + hashlib.sha256(build_id.encode()).hexdigest()}]}}
            s.log_entries.append({"timestamp": "2026-12-29T00:00:00Z", "textPayload": f"Step #0: building {image}",
                                  "labels": {"build_id": build_id}})
            return 200, {"name": f"operations/build/{request.group('project')}/{build_id}", "metadata": {"build": s.builds[build_id]}}

        @s.route("GET", builds + r"/(?P<build>[^/:]+)")
        def build_status(request):
            if (denied := s._check_deployer(request)):
                return denied
            build = s.builds.get(request.group("build"))
            return (200, build) if build else google_error(404, "NOT_FOUND", "build not found")

        @s.route("POST", builds + r"/(?P<build>[^/:]+):cancel")
        def build_cancel(request):
            if (denied := s._check_deployer(request)):
                return denied
            build = s.builds.get(request.group("build"))
            if build is None:
                return google_error(404, "NOT_FOUND", "build not found")
            build["status"] = "CANCELLED"
            return 200, build

        @s.route("GET", r"/cloudresourcemanager/v1/projects/(?P<project>[^/]+)")
        def get_project(request):
            if request.group("project") != s.project_id:
                return google_error(403, "PERMISSION_DENIED", "The caller does not have permission")
            return 200, {"projectId": s.project_id, "projectNumber": s.project_number, "lifecycleState": "ACTIVE"}

        @s.route("GET", r"/serviceusage/v1/projects/(?P<project>[^/]+)/services")
        def list_services(request):
            return 200, {"services": [{"name": f"projects/{s.project_number}/services/{api}", "state": "ENABLED"} for api in sorted(s.enabled_apis)]}

        @s.route("GET", r"/compute/compute/v1/projects/(?P<project>[^/]+)/aggregated/(?P<kind>[^/]+)")
        def aggregated(request):
            if (denied := s._check_deployer(request)):
                return denied
            if "compute.googleapis.com" not in s.enabled_apis:
                return google_error(403, "PERMISSION_DENIED", "Compute Engine API has not been used in project", reason="SERVICE_DISABLED")
            grouped = {}
            for path, item in s.items.items():
                if path.startswith("/compute/") and path.rsplit("/", 2)[-2] == request.group("kind"):
                    scope = item.get("zone") or item.get("region") or "global"
                    grouped.setdefault(scope.rsplit("/", 1)[-1], {"items": []})["items"].append(item)
            return 200, {"items": grouped}

        @s.route("GET", r"(?P<list>/(compute|container|sqladmin|redis|artifactregistry|secretmanager|run)/.+)")
        def generic_list_or_get(request):
            if (denied := s._check_deployer(request)):
                return denied
            path = request.group("list")
            api = path.split("/", 2)[1]
            if f"{ {'compute': 'compute', 'container': 'container', 'sqladmin': 'sqladmin', 'redis': 'redis', 'artifactregistry': 'artifactregistry', 'secretmanager': 'secretmanager', 'run': 'run'}[api] }.googleapis.com" not in s.enabled_apis:
                return google_error(403, "PERMISSION_DENIED", f"{api}.googleapis.com has not been used in project {s.project_number} before or it is disabled.", reason="SERVICE_DISABLED")
            if path in s.items:
                return 200, s.items[path]
            if path in s.collections:
                spec = s.collections[path]
                live = [s.items[p] for p in spec["items"] if p in s.items]
                size = int(request.query.get("pageSize") or 0) or len(live) or 1
                start = int(request.query.get("pageToken") or 0)
                page = {spec["key"]: live[start:start + size]}
                if start + size < len(live):
                    page["nextPageToken"] = str(start + size)
                return 200, page
            # GKE lists across all locations with "-".
            if path.endswith("/locations/-/clusters"):
                prefix = path[: -len("/-/clusters")]
                return 200, {"clusters": [item for p, item in s.items.items() if p.startswith(prefix) and "/clusters/" in p]}
            # An empty collection is an empty page, as on Google; only a missing item is NOT_FOUND.
            if path.rsplit("/", 1)[-1] in COLLECTIONS:
                return 200, {}
            return google_error(404, "NOT_FOUND", f"{path} not found")

        @s.route("PATCH", r"(?P<item>/(sqladmin|container|redis)/.+)")
        def generic_patch(request):
            if (denied := s._check_deployer(request)):
                return denied
            item = s.items.get(request.group("item"))
            if item is None:
                return google_error(404, "NOT_FOUND", f"{request.group('item')} not found")
            for key, value in (request.json or {}).items():
                item[key] = {**item[key], **value} if isinstance(item.get(key), dict) and isinstance(value, dict) else value
            return 200, {"name": f"operation-{uuid.uuid4().hex[:8]}", "status": "DONE", "operationType": "update"}

        @s.route("DELETE", r"(?P<item>/(compute|container|sqladmin|redis|artifactregistry|secretmanager)/.+)")
        def generic_delete(request):
            if (denied := s._check_deployer(request)):
                return denied
            if "permission_denied" in s.failures:
                return google_error(403, "PERMISSION_DENIED", "Permission denied on resource", reason="IAM_PERMISSION_DENIED")
            path = request.group("item")
            if path not in s.items:
                return google_error(404, "NOT_FOUND", f"{path} not found")
            item = s.items.pop(path)
            s.deleted.append((item.get("kind", path.split("/")[1]), path))
            return 200, {"name": f"operation-{uuid.uuid4().hex[:8]}", "status": "DONE", "operationType": "delete"}

        @s.route("POST", r"(?P<item>/compute/compute/v1/.+)/removePeering")
        def remove_peering(request):
            if (denied := s._check_deployer(request)):
                return denied
            network = s.items.get(request.group("item"))
            if network is None:
                return google_error(404, "NOT_FOUND", "network not found")
            name = (request.json or {}).get("name")
            network["peerings"] = [p for p in network.get("peerings") or [] if p.get("name") != name]
            s.deleted.append(("compute.peering", f"{request.group('item')}#{name}"))
            return 200, {"name": f"operation-{uuid.uuid4().hex[:8]}", "status": "DONE"}
