"""AwsTeardown: the AWS TeardownPort (api/cloud_providers/teardown.py) over the AWS Nuke steps.

Progress stays in NukeRun.steps (one entry per sub-step), so a run resumes where it stopped.
inventory() and verify() are the same read-only Scan, before and after."""
from __future__ import annotations

from dataclasses import replace

from api.cloud_providers.aws.teardown.nuke import _NukeContext
from api.cloud_providers.aws.teardown.scan import Scan
from api.cloud_providers.teardown import (
    Resource,
    TeardownContext,
    TeardownPort,
    VerifyReport,
)
from api.services.nuke_deployment_role import _manage_deployment_role

REMOVE_ROLE_COMMAND = "LAUNCHPAD_EXPECTED_ACCOUNT_ID={account} LAUNCHPAD_REMOVE_ALL=1 bash delete_aws_role.sh"


class AwsTeardown(TeardownPort):
    def __init__(self, infra):
        self.infra = infra
        self._contexts: dict[int, _NukeContext] = {}

    def nuke_context(self, ctx: TeardownContext) -> _NukeContext:
        from api.models.nuke_run import NukeRun

        key = id(ctx)
        if key not in self._contexts:
            run = NukeRun.objects.filter(infrastructure_id=self.infra.id).order_by("-created_at").first()
            self._contexts[key] = _NukeContext(
                infra=self.infra, run=run or NukeRun(infrastructure=self.infra), options=ctx.options,
            )
        return self._contexts[key]

    def _scan(self, ctx: TeardownContext, *, include_access: bool) -> Scan:
        nctx = self.nuke_context(ctx)
        return Scan(nctx, retain_snapshots=ctx.options.retain_snapshots).run(include_access=include_access)

    def _changed(self, ctx: TeardownContext, before: list[Resource], work) -> list[Resource]:
        """Runs `work`, then reports each resource from `before` that the rescan no longer finds as deleted."""
        work()
        after = {r.id for r in self._scan(ctx, include_access=False).leftovers}
        done = []
        for resource in before:
            if resource.id not in after and resource.owner != "access":
                deleted = resource.with_status("deleted")
                ctx.emit(deleted)
                done.append(deleted)
        return done

    def inventory(self, ctx: TeardownContext) -> list[Resource]:
        return self._scan(ctx, include_access=True).leftovers

    def _run(self, ctx: TeardownContext, *steps: str) -> None:
        nctx = self.nuke_context(ctx)
        for key in steps:
            getattr(nctx, f"step_{key}")()

    def destroy(self, ctx: TeardownContext) -> list[Resource]:
        before = self._scan(ctx, include_access=False).leftovers
        return self._changed(ctx, before, lambda: self._run(
            ctx, "apps", "custom_domains", "databases", "terraform_teardown"))

    def sweep(self, ctx: TeardownContext) -> list[Resource]:
        before = self._scan(ctx, include_access=False).leftovers
        return self._changed(ctx, before, lambda: self._run(ctx, "leftovers", "sweep", "state_backend"))

    def verify(self, ctx: TeardownContext) -> VerifyReport:
        scan = self._scan(ctx, include_access=False)
        return VerifyReport(leftovers=scan.leftovers, checked_scopes=scan.checked, unchecked_scopes=scan.unchecked)

    def revoke_access(self, ctx: TeardownContext) -> list[Resource]:
        detail = _manage_deployment_role(self.nuke_context(ctx))
        return access_resources(self.infra, detail)

    def steps(self, ctx: TeardownContext) -> list:
        nctx = self.nuke_context(ctx)
        labels = {
            "apps": "Delete the apps' services, images and logs",
            "custom_domains": "Remove custom domains (CloudFront, certificate, DNS records)",
            "databases": "Delete database snapshots",
            "terraform_teardown": "Delete what Terraform created",
            "leftovers": "Delete builds, log groups and task definitions outside Terraform",
            "sweep": "Delete anything else still tagged with this infrastructure",
            "state_backend": "Delete Terraform state",
            "verify": "Check nothing billable is left",
            "deployment_role": "Remove Launchpad's access",
        }
        return [(key, labels[key], (lambda _ctx, fn=fn: fn(nctx)), resumable) for key, fn, resumable in nctx.STEPS]


def access_resources(infra, detail: dict) -> list[Resource]:
    """The deployment-role step's detail as Resources: deleted, kept for a sibling, or a customer step."""
    if not isinstance(detail, dict) or detail.get("mock"):
        return []
    role = Resource(
        kind="iam:role", id=f"arn:aws:iam::{infra.code}:role/LaunchpadDeploymentRole", name="LaunchpadDeploymentRole",
        location="global", billable=False, usd_per_day=0.0, owner="access",
    )
    action = detail.get("action")
    if action == "customer_delete_required":
        return [replace(
            role, status="manual", link=detail.get("console_url", ""),
            reason="CloudFormation owns the role: delete the stack to remove Launchpad's access",
            manual_commands=("aws cloudformation delete-stack --region us-east-1 --stack-name <your Launchpad stack>",),
        )]
    if action == "kept":
        return [role.with_status("retained", detail.get("reason", "shared with another infrastructure"))]
    resources = [role.with_status("deleted", detail.get("reason", ""))]
    if detail.get("oidc_provider") == "deleted":
        resources.append(Resource(kind="iam:oidc-provider", id="launchpad-oidc-provider", location="global",
                                  billable=False, usd_per_day=0.0, owner="access", status="deleted"))
    elif detail.get("oidc_provider") == "kept":
        resources.append(Resource(
            kind="iam:oidc-provider", id="launchpad-oidc-provider", location="global", billable=False,
            usd_per_day=0.0, owner="access", status="retained", reason=detail.get("oidc_provider_reason", ""),
            manual_commands=(REMOVE_ROLE_COMMAND.format(account=infra.code),),
        ))
    return resources
