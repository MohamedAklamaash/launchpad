"""Bring-your-own Kubernetes teardown: everything Launchpad deployed lives in one namespace the
onboarding script created, so teardown empties that namespace, then revokes Launchpad's access by
deleting its ServiceAccount (which owns its Role, RoleBinding, token and pull secret).

What the namespace-scoped token cannot do is left to the customer-run
app_scripts/delete_k8s_service_account.sh and reported as `manual`: deleting the namespace itself,
and volumes whose reclaim policy is Retain (PersistentVolumes are cluster-scoped; the token cannot
read them). That script's `--verify --json` report is the final certificate.

Every call goes through `adapter.cluster_ops(infra)` (byo/ops.py), so the same code runs over
direct API access and over the in-cluster agent.
"""
from __future__ import annotations

from dataclasses import replace

from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.cloud_providers.byo.ops import ClusterObject, Forbidden
from api.cloud_providers.teardown import (
    AccessRequired,
    Resource,
    Retryable,
    TeardownPort,
    VerifyReport,
)
from api.services import provisioning_messages as msg

# Deletion order: stop traffic, release load balancers, stop workloads, then free volumes.
# LoadBalancer Services go before everything else so their address is released while the
# controller that owns it still runs.
DELETE_ORDER = (
    "ingresses",
    "services",
    "horizontalpodautoscalers",
    "cronjobs",
    "jobs",
    "deployments",
    "statefulsets",
    "daemonsets",
    "networkpolicies",
    "configmaps",
    "persistentvolumeclaims",
)
# Objects Kubernetes itself puts in every namespace; they go with it.
BUILT_IN = {("configmaps", "kube-root-ca.crt"), ("serviceaccounts", "default")}
LB_USD_PER_DAY = 0.60
VOLUME_USD_PER_GB_MONTH = 0.10
REMOVAL_SCRIPT = "app_scripts/delete_k8s_service_account.sh"
WAIT_SECONDS = 15

_UNITS = {"Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}


def volume_usd_per_day(storage: str) -> float | None:
    number = storage.rstrip("".join(set("".join(_UNITS))))
    unit = storage[len(number):]
    try:
        gb = float(number) * _UNITS.get(unit, 1) / 1e9
    except ValueError:
        return None
    return round(gb * VOLUME_USD_PER_GB_MONTH / 30, 2)


def _test_registry_over_http() -> bool:
    import os

    return os.environ.get("LAUNCHPAD_TEST_REGISTRY_HTTP", "").lower() == "true"


class ByoTeardown(TeardownPort):
    def __init__(self, adapter):
        self.adapter = adapter

    # ── helpers ──────────────────────────────────────────────────────────────

    def _names(self):
        return self.adapter.policy_module().names()

    def _namespace(self, ctx) -> str:
        return (ctx.infra.provider_identity or {}).get("namespace") or self._names()["default_namespace"]

    def _script(self, ctx, *flags) -> str:
        env = f"LAUNCHPAD_NAMESPACE={self._namespace(ctx)} LAUNCHPAD_INFRA_ID={ctx.infra.id}"
        return " ".join([env, "bash delete_k8s_service_account.sh", *flags])

    def _ops(self, ctx):
        return self.adapter.cluster_ops(ctx.infra)

    def _resource(self, ctx, obj: ClusterObject, status="present", reason="") -> Resource:
        namespace = self._namespace(ctx)
        billable, usd = False, None
        if obj.kind == "services" and obj.service_type == "LoadBalancer":
            billable, usd = True, LB_USD_PER_DAY
            reason = reason or "LoadBalancer Service: holds a cloud or MetalLB address until deleted"
        elif obj.kind == "persistentvolumeclaims":
            billable, usd = True, volume_usd_per_day(obj.storage)
            reason = reason or (
                f"volume claim ({obj.storage or 'size unknown'}) bound to volume {obj.volume_name or 'none'}; "
                "a volume with reclaim policy Retain outlives it and is removed by the customer script")
        return Resource(
            kind=f"byo:{obj.kind}", id=f"{namespace}/{obj.kind}/{obj.name}", name=obj.name, location=namespace,
            billable=billable, usd_per_day=usd, owner="terraform", status=status, reason=reason,
            manual_commands=(f"kubectl -n {namespace} delete {obj.kind} {obj.name}",),
        )

    def _contents(self, ctx, ops) -> list[ClusterObject]:
        """Every object Launchpad must remove from the namespace, in deletion order. Objects owned
        by Launchpad's ServiceAccount (its access, and the in-cluster agent) are left for
        revoke_access, which removes them all with the ServiceAccount."""
        access_owner = f"ServiceAccount/{self._names()['service_account']}"
        found = []
        try:
            for kind in DELETE_ORDER:
                objects = ops.list(kind)
                if kind == "services":
                    objects.sort(key=lambda o: o.service_type != "LoadBalancer")
                found += [o for o in objects if (o.kind, o.name) not in BUILT_IN and access_owner not in o.owners]
        except Forbidden as e:
            raise AccessRequired(
                f"Launchpad's Role cannot {e.verb} {e.kind} in your cluster (policy version older than 2). "
                f"Run the Refresh policy command, or remove everything yourself: {self._script(ctx)}"
            ) from None
        return found

    def _manual_followups(self, ctx) -> list[Resource]:
        namespace = self._namespace(ctx)
        followups = []
        if self.adapter.discovery_scope(ctx.infra) == "cluster":
            role = self._names()["cluster_role"]
            followups.append(Resource(
                kind="byo:clusterrolebinding", id=f"cluster/{role}", name=role, location="cluster", billable=False,
                owner="access", status="manual",
                reason=("cluster-wide read-only access; cluster-scoped, so it does not go with the ServiceAccount "
                        "and grants nothing once that account is deleted"),
                manual_commands=(f"kubectl delete clusterrolebinding,clusterrole {role}", self._script(ctx)),
            ))
        return followups + [
            Resource(
                kind="byo:namespace", id=namespace, name=namespace, location="cluster", billable=False,
                owner="sweep", status="manual",
                reason="Launchpad's token is namespace-scoped and cannot delete the namespace itself",
                manual_commands=(self._script(ctx), self._script(ctx, "--verify", "--json", "launchpad-report.json")),
            ),
            Resource(
                kind="byo:retained-volumes", id=f"{namespace}/persistentvolumes", name="volumes with reclaim policy Retain",
                location="cluster", billable=True, owner="sweep", status="manual",
                reason=("Launchpad cannot read PersistentVolumes: a volume with reclaim policy Retain that was bound "
                        "to a claim in this namespace keeps its disk (and its cost) until the customer script deletes it"),
                manual_commands=(self._script(ctx, "--verify"),),
            ),
        ]

    def _image_refs(self, ctx) -> list[tuple[str, str, str]]:
        """(app name, repository, tag) for every image the orchestrator says Launchpad pushed.
        With a registry path (ghcr.io/acme/launchpad) every app shares that repository and is told
        apart by its `<app>-<commit>` tag; a bare host gets one repository per app."""
        registry = ((ctx.infra.provider_identity or {}).get("registry") or "").rstrip("/")
        refs = []
        for artifact in ctx.app_artifacts or ():
            name = str(artifact.get("name") or "")
            repository = artifact.get("image_repository") or (registry if "/" in registry else f"{registry}/{name}")
            if registry and repository.split("/", 1)[0] != registry.split("/", 1)[0]:
                continue  # only the registry the customer gave Launchpad
            for tag in artifact.get("tags") or ():
                refs.append((name, repository, str(tag)))
        return refs

    def _image(self, name, repository, tag, status="present", reason="") -> Resource:
        from api.cloud_providers.byo.registry_cleanup import manual_commands

        return Resource(
            kind="byo:image", id=f"{repository}:{tag}", name=f"{name}:{tag}", location=repository.split("/", 1)[0],
            billable=True, owner="sweep", status=status,
            reason=reason or "image Launchpad pushed to your registry; registries bill for storage",
            manual_commands=manual_commands(repository, tag),
        )

    def _images(self, ctx) -> list[Resource]:
        return [self._image(name, repository, tag) for name, repository, tag in self._image_refs(ctx)]

    # ── TeardownPort ─────────────────────────────────────────────────────────

    def inventory(self, ctx):
        with self._ops(ctx) as ops:
            resources = [self._resource(ctx, obj) for obj in self._contents(ctx, ops)]
        resources += self._images(ctx)
        resources.append(self._access_resource(ctx, "present"))
        return resources + self._manual_followups(ctx)

    def destroy(self, ctx):
        done, waiting = [], []
        with self._ops(ctx) as ops:
            for obj in self._contents(ctx, ops):
                if obj.terminating:
                    waiting.append(obj)
                    continue
                try:
                    ops.delete(obj.kind, obj.name)
                except Forbidden as e:
                    raise AccessRequired(
                        f"Launchpad's Role cannot delete {e.kind} (policy version older than 2): run the Refresh "
                        f"policy command, or {self._script(ctx)}") from None
                resource = self._resource(ctx, obj, status="deleted")
                ctx.emit(resource)
                done.append(resource)
                if obj.finalizers:
                    waiting.append(obj)
            still = [o for o in waiting if ops.get(o.kind, o.name) is not None]
        if still:
            held = ", ".join(f"{o.kind}/{o.name} ({', '.join(o.finalizers) or 'terminating'})" for o in still)
            raise Retryable(f"Waiting for Kubernetes to finish deleting {held}", retry_after=WAIT_SECONDS)
        return done

    def sweep(self, ctx):
        """Deletes the image tags Launchpad pushed, with the registry credential sealed at
        onboarding and through the SSRF-pinned client. A registry that refuses deletes over its
        API leaves those tags as manual steps."""
        from api.cloud_providers.byo import cluster
        from api.cloud_providers.byo.registry_cleanup import (
            RegistryClient,
            split_repository,
        )

        refs = self._image_refs(ctx)
        if not refs:
            return []
        try:
            login = cluster.registry_login(ctx.infra)
        except ProvisioningUnavailable:
            login = None
        clients, results = {}, []
        for name, repository, tag in refs:
            if login is None:
                resource = self._image(name, repository, tag, "manual", "Launchpad holds no push credential for this registry")
            else:
                host, path = split_repository(repository)
                try:
                    client = clients.get(host) or clients.setdefault(host, RegistryClient(
                        host, login["username"], login["password"], http=_test_registry_over_http()))
                    outcome = client.delete_tag(path, tag)
                    status = {"deleted": "deleted", "absent": "deleted"}.get(outcome.outcome, "manual")
                    resource = self._image(name, repository, tag, status, outcome.reason)
                except Exception as e:
                    resource = self._image(name, repository, tag, "manual",
                                           f"could not reach the registry ({type(e).__name__})")
            ctx.emit(resource)
            results.append(resource)
        return results

    def verify(self, ctx):
        namespace = self._namespace(ctx)
        with self._ops(ctx) as ops:
            left = self._contents(ctx, ops)
        leftovers = []
        for obj in left:
            reason = ""
            if obj.terminating:
                reason = f"still terminating; held by {', '.join(obj.finalizers) or 'its controller'}"
            leftovers.append(self._resource(ctx, obj, reason=reason))
        return VerifyReport(leftovers=tuple(leftovers), checked_scopes=(f"objects in namespace {namespace}",))

    def _access_resource(self, ctx, status) -> Resource:
        namespace = self._namespace(ctx)
        account = self._names()["service_account"]
        return Resource(
            kind="byo:serviceaccount", id=f"{namespace}/serviceaccounts/{account}", name=account, location=namespace,
            billable=False, owner="access", status=status,
            reason="Launchpad's ServiceAccount; it owns the Role, RoleBinding, token and pull secret",
            manual_commands=(f"kubectl -n {namespace} delete serviceaccount {account}",),
        )

    def revoke_access(self, ctx):
        """Deletes Launchpad's ServiceAccount (its Role, RoleBinding, token, pull secret and, in
        agent mode, the agent itself go with it). In agent mode Launchpad then forgets the agent's
        token, so the agent can never poll again and the transport answers 401: the proof
        verify_access_revoked needs, since the agent that could have asked the cluster is gone."""
        from api.cloud_providers.byo import agent

        agent_mode = agent.is_agent_mode(ctx.infra)
        results = [self._delete_service_account(ctx, agent_mode)]
        if agent_mode:
            agent.forget(ctx.infra)
            forgotten = Resource(
                kind="byo:agent-token", id=f"{ctx.infra.id}/agent", name="in-cluster agent token",
                location=self._namespace(ctx), billable=False, owner="access", status="deleted",
                reason="Launchpad no longer accepts the in-cluster agent; its next poll is refused and it exits",
            )
            ctx.emit(forgotten)
            results.append(forgotten)
        return results

    def _delete_service_account(self, ctx, agent_mode: bool) -> Resource:
        names = self._names()
        account = names["service_account"]
        namespace = self._namespace(ctx)
        try:
            with self._ops(ctx) as ops:
                ops.delete("serviceaccounts", account)
        except Forbidden:
            manual = replace(
                self._access_resource(ctx, "manual"),
                reason="policy version 1 cannot delete its own ServiceAccount",
                manual_commands=(
                    f"kubectl -n {namespace} delete serviceaccount,rolebinding,role {account}",
                    f"kubectl -n {namespace} delete secret {names['token_secret']} {names['pull_secret']} --ignore-not-found",
                ),
            )
            ctx.emit(manual)
            return manual
        except ProvisioningUnavailable as e:
            # A resumed run: the ServiceAccount (or the agent's token) is already gone, so the
            # cluster or Launchpad rejects the credential.
            if str(e) != msg.BYO_TOKEN_REJECTED:
                if not agent_mode:
                    raise
                # The agent died with an earlier delete, or is offline: Launchpad cannot confirm.
                manual = replace(
                    self._access_resource(ctx, "manual"),
                    reason="the in-cluster agent is not answering, so Launchpad cannot confirm its ServiceAccount is gone",
                    manual_commands=(f"kubectl -n {namespace} delete serviceaccount {account} --ignore-not-found",
                                     self._script(ctx, "--verify")),
                )
                ctx.emit(manual)
                return manual
        revoked = self._access_resource(ctx, "deleted")
        ctx.emit(revoked)
        return revoked

    def verify_access_revoked(self, ctx):
        try:
            with self._ops(ctx) as ops:
                accepted = ops.credential_accepted()
        except ProvisioningUnavailable as e:
            # Unreachable, or (agent mode) no agent checked in: not yet a proof either way.
            raise Retryable(f"Could not ask the cluster whether Launchpad's token still works: {e}",
                            retry_after=WAIT_SECONDS) from None
        if accepted:
            raise Retryable("The cluster still accepts Launchpad's token; waiting for the ServiceAccount to go",
                            retry_after=WAIT_SECONDS)
        return VerifyReport(
            leftovers=tuple(self._manual_followups(ctx)),
            checked_scopes=("Launchpad's token is rejected by the API server (HTTP 401)",),
        )

    def steps(self, ctx):
        return [
            ("destroy", "Delete apps, Services, load balancers and volume claims in your namespace", self.destroy, True),
            ("sweep", "List images Launchpad pushed to your registry", self.sweep, False),
            ("verify", "Check the namespace is empty", self.verify, False),
            ("revoke_access", "Delete Launchpad's ServiceAccount (its Role, RoleBinding and token go with it)",
             self.revoke_access, False),
            ("verify_access_revoked", "Confirm the cluster rejects Launchpad's token", self.verify_access_revoked, False),
        ]
