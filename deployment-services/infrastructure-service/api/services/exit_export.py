import io
import uuid
import zipfile

from api.cloud_providers.aws.iam_policy.live_diff import POLICY_NAME, ROLE_NAME
from api.models.environment import Environment
from api.repositories.infrastructure import InfrastructureRepository
from api.services.infrastructure import validate_aws_region, validate_vpc_cidr
from api.services.org_authz import Capability, get_infra_with_capability, orgs_enabled
from api.services.terraform_worker import (
    DEFAULT_EKS_CLUSTER_VERSION,
    TF_MODULES_DIR,
    TerraformWorker,
)
from django.conf import settings
from shared.enums.orchestrator import ComputeType
from shared.resilience.http_client import ResilientHttpClient

MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_UPSTREAM_RESPONSE_BYTES = 10 * 1024 * 1024


class ExitExportNotFound(Exception):
    pass


class ExitExportForbidden(Exception):
    pass


class ExitExportUpstreamError(Exception):
    pass


class ExitExportTooLarge(Exception):
    pass


def _safe_component(value: str) -> str:
    return str(uuid.UUID(str(value)))


def _app_paths(app_id: str) -> str:
    return f"apps/{_safe_component(app_id)}"


def _terraform_bundle(infra) -> tuple[str, str, dict]:
    metadata = infra.metadata or {}
    if metadata.get("aws_region") is not None:
        validate_aws_region(metadata["aws_region"])
    if metadata.get("vpc_cidr") is not None:
        validate_vpc_cidr(metadata["vpc_cidr"])

    region = metadata.get("aws_region", "us-west-2")
    account_id = infra.code or "default"
    compute_type = infra.compute_type
    infra_id = str(infra.id)
    bucket = f"launchpad-tf-state-{account_id}-{region}"
    table = f"launchpad-tf-locks-{account_id}-{region}"
    key = f"infra/{infra_id}/terraform.tfstate"

    live_dbs = TerraformWorker._live_dbs_for_infra(infra_id)
    vars = {
        "environment": f"cli-{infra_id}",
        "owner": str(infra.user_id),
        "project": "launchpad-infra",
        "aws_region": region,
        "vpc_cidr": metadata.get("vpc_cidr", "10.0.0.0/16"),
        "cluster_version": metadata.get("cluster_version", DEFAULT_EKS_CLUSTER_VERSION),
        "db_app_sg_id": "",
    }
    main_tf = TerraformWorker._generate_config(vars, infra_id, bucket, table, region, compute_type, account_id)
    backend_hcl = (
        f'bucket         = "{bucket}"\n'
        f'key            = "{key}"\n'
        f'region         = "{region}"\n'
        f'dynamodb_table = "{table}"\n'
        f'encrypt        = true\n'
    )
    facts = {
        "state_bucket": bucket, "lock_table": table, "state_key": key,
        "has_live_managed_database": live_dbs.exists(),
    }
    return main_tf, backend_hcl, facts


_ALLOWED_MODULE_FILE_SUFFIXES = frozenset({".tf"})


def _terraform_module_files() -> dict:
    files = {}
    modules_dir = TF_MODULES_DIR / "modules"
    for module in sorted(modules_dir.iterdir()):
        if module.is_symlink() or not module.is_dir():
            continue
        module_real = module.resolve()
        for path in sorted(module.rglob("*")):
            if path.is_symlink() or not path.is_file():
                continue
            if path.suffix not in _ALLOWED_MODULE_FILE_SUFFIXES:
                continue
            try:
                resolved = path.resolve(strict=True)
            except OSError:
                continue
            if resolved != module_real and module_real not in resolved.parents:
                continue
            files[f"terraform/modules/{module.name}/{path.relative_to(module)}"] = path.read_bytes()
    return files


def _copy_terraform_modules(zf: zipfile.ZipFile) -> None:
    for name, content in _terraform_module_files().items():
        zf.writestr(name, content)


def _account_role_arns(infra) -> dict:
    account_id = infra.code or "<account-id>"
    return {
        "role_arn": f"arn:aws:iam::{account_id}:role/{ROLE_NAME}",
        "policy_name": POLICY_NAME,
    }


def _render_readme(infra, environment, inventory: dict, tf_facts: dict) -> str:
    account_id = infra.code or "<account-id>"
    region = (infra.metadata or {}).get("aws_region", "us-west-2")
    codebuild = inventory.get("codebuild", {})
    codebuild_project_arn = (
        f"arn:aws:codebuild:{region}:{account_id}:project/{codebuild.get('project_name')}"
    )
    codebuild_role_arn = f"arn:aws:iam::{account_id}:role/{codebuild.get('role_name')}"

    lines = [
        f"# Launchpad exit export — infrastructure {infra.id}",
        "",
        (
            "This archive documents what Launchpad has deployed into your AWS account so "
            "you can keep running it without Launchpad. Nothing here changes anything in "
            "your account — see REVOCATION.md for the change you make yourself to revoke access."
        ),
        "",
        "## Inventory",
        "",
        f"- Compute type: `{infra.compute_type}`",
        f"- AWS account: `{account_id}`, region `{region}`",
        f"- VPC: `{environment.vpc_id if environment else 'unknown'}`",
        f"- ALB: `{environment.alb_arn if environment else 'unknown'}` (`{environment.alb_dns if environment else 'unknown'}`)",
        f"- ECR repository: `{environment.ecr_repository_url if environment else 'unknown'}`",
        f"- ECS task execution role: `{environment.ecs_task_execution_role_arn if environment else 'unknown'}`" if infra.compute_type != ComputeType.EKS else f"- EKS cluster: `{environment.cluster_arn if environment else 'unknown'}`",
        (
            f"- CodeBuild project: `{codebuild_project_arn}` (only present for infrastructures "
            "onboarded before Launchpad's platform-side builds; may not exist in your account)"
        ),
        f"- CodeBuild service role: `{codebuild_role_arn}`",
        "",
        "### Applications",
        "",
    ]
    for app in inventory.get("apps", []):
        lines.append(f"#### {app['name']} (`{app['id']}`)")
        lines.append(f"- Repository: {app['repo_url']} (branch `{app['branch']}`)")
        if infra.compute_type == ComputeType.EKS:
            refs = app.get("runtime_refs") or {}
            lines.append(f"- Namespace: `{refs.get('namespace', 'unknown')}`")
            lines.append(f"- Deployment/Service/Ingress: `{refs.get('deployment', app['slug'])}`")
            lines.append(f"- Manifest: `apps/{app['id']}/k8s-manifest.json`")
        else:
            lines.append(f"- ECS service: `{app.get('service_arn') or 'unknown'}`")
            lines.append(f"- Task definition: `{app.get('task_definition_arn') or 'unknown'}`")
            lines.append(f"- Target group: `{app.get('target_group_arn') or 'unknown'}`")
            lines.append(f"- Listener rule: `{app.get('listener_rule_arn') or 'unknown'}`")
            lines.append(f"- Task definition (redacted, cleaned): `apps/{app['id']}/task-definition.json`")
        lines.append("")

    lines += [
        "## Terraform-managed resources",
        "",
        (
            "Networking, IAM, ALB/ECS or EKS cluster scaffolding, and any managed database "
            "are Terraform-managed and already live in your account's own state:"
        ),
        f"- State bucket: `{tf_facts['state_bucket']}`",
        f"- Lock table: `{tf_facts['lock_table']}`",
        f"- State key: `{tf_facts['state_key']}`",
        "",
        (
            "`terraform/main.tf` + `terraform/modules/` reproduce exactly what Launchpad's "
            "provisioning worker generates today for this infrastructure's compute type "
            "and current managed-database set; `terraform/backend.hcl` restates the same "
            "backend block as a `-backend-config` file. Run `terraform init` from "
            "`terraform/` to pick the state back up."
        ),
    ]
    if tf_facts["has_live_managed_database"]:
        lines.append(
            "\n**This infrastructure has a live managed database.** The generated "
            "`main.tf`'s database module block(s) have `app_security_group_id = \"\"` — "
            "fill in the id of the security group named for this infrastructure "
            "(`aws ec2 describe-security-groups --filters Name=group-name,Values=infra-*-fargate-sg`) "
            "before running `terraform apply` again."
        )

    lines += [
        "",
        "## Build",
        "",
        (
            "Images are built in your AWS account by this infrastructure's CodeBuild "
            "project, which `terraform/modules/build` defines along with its buildspec "
            "(infrastructures onboarded before policy v11 have none yet). "
            "`build/env.example` lists each app's repository, branch, "
            "Dockerfile path, and build context, with `GITHUB_TOKEN` always shown as "
            "`<redacted>` — Launchpad never stores this value in a form this export can "
            "read; supply your own and `docker build` the same path to rebuild an image "
            "yourself."
        ),
        "",
        "## GitHub webhooks",
        "",
        "Remove these from each repository's Settings → Webhooks — they point at Launchpad and will fail silently once you revoke access:",
        "",
    ]
    webhook_apps = [a for a in inventory.get("apps", []) if a.get("webhook_url")]
    if webhook_apps:
        for app in webhook_apps:
            lines.append(f"- **{app['name']}** (`{app['repo_url']}`): `{app['webhook_url']}`")
    else:
        lines.append("- No application on this infrastructure has an active webhook.")

    lines += [
        "",
        "## DNS and custom domains",
        "",
        (
            f"This infrastructure's platform hostnames under `{infra.dns_label or '<unset>'}."
            f"{getattr(settings, 'RESERVED_DOMAIN_SUFFIX', 'launchpad.app')}` stop resolving "
            "once you complete the exit action (or once the infrastructure is deleted) — "
            "Launchpad's platform DNS zone is not part of your account and is not "
            "handed over. Point any production traffic at your own custom domain before "
            "then; a CNAME to your ALB (ECS) or Ingress hostname (EKS) works the same way "
            "your platform hostname did."
        ),
        "",
        "## Revocation",
        "",
        "See REVOCATION.md.",
        "",
    ]
    return "\n".join(lines)


def _render_keyless_revocation(infra) -> str:
    from api.cloud_providers.aws import trust
    from api.services import oidc_issuer

    role_arns = _account_role_arns(infra)
    subject = trust.web_identity_subject(infra)
    try:
        host = oidc_issuer.issuer_host()
    except oidc_issuer.OidcIssuerError:
        host = "<launchpad issuer host>"
    provider_arn = f"arn:aws:iam::{infra.code}:oidc-provider/{host}"
    return "\n".join([
        "# Revoking Launchpad's access",
        "",
        (
            "Launchpad's only access to your account is the role below, which trusts Launchpad's OIDC "
            f"issuer (`{host}`) for tokens whose subject is `{subject}`. Launchpad holds no AWS keys for "
            "this account: removing that subject from the trust policy revokes it immediately."
        ),
        "",
        "## Step 1: check whether another infrastructure shares this role",
        "",
        "```",
        f"aws iam get-role --role-name {ROLE_NAME} --query 'Role.AssumeRolePolicyDocument.Statement'",
        "```",
        "",
        (
            f"- If the statement trusting `{provider_arn}` lists only `{subject}` under `{host}:sub`, and "
            "no other statement is present, no other infrastructure uses this role: go to Step 3."
        ),
        "- Otherwise go to Step 2 and do not delete the role.",
        "",
        "## Step 2: remove only this infrastructure's subject (other infrastructures present)",
        "",
        (
            f"Rewrite the trust policy from Step 1 with `{subject}` removed from the `{host}:sub` list "
            "(drop that statement if the list becomes empty), keeping every other statement as is:"
        ),
        "",
        "```",
        f"aws iam update-assume-role-policy --role-name {ROLE_NAME} --policy-document file://trust.json",
        "```",
        "",
        "## Step 3: delete the role (only when this was the last infrastructure on it)",
        "",
        f"1. Detach and delete the policy `{role_arns['policy_name']}` from the role `{ROLE_NAME}`.",
        f"2. Delete the role: `aws iam delete-role --role-name {ROLE_NAME}`.",
        f"   (Role ARN: `{role_arns['role_arn']}`)",
        (
            "3. If no other role in this account trusts Launchpad's issuer, delete the OIDC identity "
            f"provider too: `aws iam delete-open-id-connect-provider --open-id-connect-provider-arn {provider_arn}`."
        ),
        (
            "4. Nothing else Launchpad ever created in your account depends on this role "
            "existing — your applications, load balancer, and any managed database keep "
            "running unaffected."
        ),
        "",
    ])


def _render_revocation(infra) -> str:
    from api.cloud_providers.aws import trust

    if trust.trust_mode(infra) == trust.WEB_IDENTITY:
        return _render_keyless_revocation(infra)
    role_arns = _account_role_arns(infra)
    infra_id = str(infra.id)
    platform_principal_arn = settings.LAUNCHPAD_PLATFORM_PRINCIPAL_ARN
    return "\n".join([
        "# Revoking Launchpad's access",
        "",
        (
            "Launchpad's only access to your account is the cross-account role below, "
            "assumed with `ExternalId` equal to this infrastructure's id "
            f"(`{infra_id}`)."
        ),
        "",
        (
            "**This AWS account may host more than one Launchpad infrastructure sharing "
            "this role** (`create_aws_role.sh` is idempotent per-account, not per-infra: "
            "onboarding or refreshing a second infrastructure here adds its ExternalId "
            "to the same role rather than replacing this one's). Deleting the role "
            "outright would revoke access for those other infrastructures too, not just "
            "this one — check first."
        ),
        "",
        "## Step 1: check whether another infrastructure shares this role",
        "",
        "```",
        f"aws iam get-role --role-name {ROLE_NAME} \\",
        '  --query \'Role.AssumeRolePolicyDocument.Statement[0].Condition.StringEquals."sts:ExternalId"\'',
        "```",
        "",
        (
            f"- If this prints only `{infra_id}` (a bare string, or a one-element list), "
            "no other infrastructure is trusted on this role — skip to Step 3."
        ),
        (
            f"- If it prints a list containing `{infra_id}` **and other ids**, this "
            "account hosts other Launchpad infrastructures on this same role. Continue "
            "to Step 2 — do not delete the role."
        ),
        "",
        "## Step 2: remove only this infrastructure's ExternalId (other ids present)",
        "",
        (
            "Rewrite the trust policy with every id from Step 1's output **except** "
            f"`{infra_id}`, keeping the Principal exactly as shown by `get-role` above:"
        ),
        "",
        "```",
        f"aws iam update-assume-role-policy --role-name {ROLE_NAME} --policy-document '{{",
        '  "Version": "2012-10-17",',
        '  "Statement": [{',
        '    "Effect": "Allow",',
        f'    "Principal": {{"AWS": "{platform_principal_arn}"}},',
        '    "Action": "sts:AssumeRole",',
        '    "Condition": {"StringEquals": {"sts:ExternalId": ["<remaining-id-1>", "<remaining-id-2>", ...]}}',
        "  }]",
        "}'",
        "```",
        "",
        (
            "This revokes Launchpad's access to *this* infrastructure only; the other "
            "infrastructure(s) on this role keep working. Stop here — do not run Step 3."
        ),
        "",
        "## Step 3: delete the role (only when this was the last infrastructure on it)",
        "",
        f"1. Detach and delete the policy `{role_arns['policy_name']}` from the role `{ROLE_NAME}`.",
        f"2. Delete the role: `aws iam delete-role --role-name {ROLE_NAME}`.",
        f"   (Role ARN: `{role_arns['role_arn']}`)",
        (
            "3. Nothing else Launchpad ever created in your account depends on this role "
            "existing — your applications, load balancer, and any managed database keep "
            "running unaffected."
        ),
        "",
    ])


def aws_exit_files(infra, environment, inventory: dict) -> dict:
    main_tf, backend_hcl, tf_facts = _terraform_bundle(infra)
    files = {
        "README.md": _render_readme(infra, environment, inventory, tf_facts),
        "REVOCATION.md": _render_revocation(infra),
        "terraform/main.tf": main_tf,
        "terraform/backend.hcl": backend_hcl,
        **_terraform_module_files(),
    }
    env_lines = []
    for app in inventory.get("apps", []):
        env_lines.append(f"# {app['name']}")
        env_lines.append(f"REPO_URL={app['repo_url']}")
        env_lines.append(f"BRANCH={app['branch']}")
        env_lines.append(f"APP_NAME={app['slug']}")
        env_lines.append(f"DOCKERFILE_PATH={app['dockerfile_path'] or 'Dockerfile'}")
        env_lines.append(f"BUILD_CONTEXT={app['build_context'] or ''}")
        env_lines.append("GITHUB_TOKEN=<redacted>")
        env_lines.append("")
    files["build/env.example"] = "\n".join(env_lines)
    for app in inventory.get("apps", []):
        path = _app_paths(app["id"])
        if app.get("task_definition_json"):
            files[f"{path}/task-definition.json"] = app["task_definition_json"]
        if app.get("k8s_manifest_json"):
            files[f"{path}/k8s-manifest.json"] = app["k8s_manifest_json"]
    return files


def zip_files(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


def build_archive(infra, environment, inventory: dict) -> bytes:
    from api.cloud_providers.registry import adapter_for

    data = zip_files(adapter_for(infra.cloud_provider).exit_export_files(infra, environment, inventory))
    if len(data) > MAX_ARCHIVE_BYTES:
        raise ExitExportTooLarge(f"Exit export exceeded {MAX_ARCHIVE_BYTES} bytes")
    return data


class ExitExportService:
    def __init__(self):
        self.infra_repo = InfrastructureRepository()
        self._app_client = ResilientHttpClient(
            name="ApplicationServiceExportClient",
            base_url=settings.APPLICATION_SERVICE_URL,
            timeout=settings.EXIT_EXPORT_UPSTREAM_TIMEOUT_SECONDS,
        )

    def get_owned_infra(self, user_id, infra_id, actor=None):
        if orgs_enabled():
            try:
                return get_infra_with_capability(actor, infra_id, Capability.EXIT)
            except LookupError:
                raise ExitExportNotFound("Infrastructure not found") from None
            except PermissionError:
                raise ExitExportForbidden("Only the infrastructure owner can export this infrastructure") from None
        try:
            uuid.UUID(str(infra_id))
        except ValueError:
            raise ExitExportNotFound("Infrastructure not found")
        infra = self.infra_repo.get_by_id(user_id, infra_id)
        if not infra:
            raise ExitExportNotFound("Infrastructure not found")
        if str(infra.user_id) != str(user_id):
            raise ExitExportForbidden("Only the infrastructure owner can export this infrastructure")
        return infra

    def fetch_app_inventory(self, infra, authorization_header: str | None) -> dict:
        headers = {"X-INTERNAL-TOKEN": settings.INTERNAL_AUTH_TOKEN}
        if authorization_header:
            headers["Authorization"] = authorization_header
        try:
            response = self._app_client.get(
                f"/api/v1/infrastructures/{infra.id}/export-inventory/", headers=headers,
                timeout=(2, settings.EXIT_EXPORT_UPSTREAM_TIMEOUT_SECONDS),
                allow_redirects=False,
            )
        except Exception as e:
            raise ExitExportUpstreamError(str(type(e).__name__)) from e
        finally:
            self._app_client.session.cookies.clear()
        if response.status_code != 200:
            raise ExitExportUpstreamError(f"export-inventory returned {response.status_code}")
        if len(response.content) > MAX_UPSTREAM_RESPONSE_BYTES:
            raise ExitExportUpstreamError("export-inventory response exceeded the size limit")
        return response.json()

    def build(self, infra, authorization_header: str | None) -> tuple[bytes, int]:
        inventory = self.fetch_app_inventory(infra, authorization_header)
        environment = Environment.objects.filter(infrastructure_id=infra.id).first()
        zip_bytes = build_archive(infra, environment, inventory)
        return zip_bytes, len(inventory.get("apps", []))
