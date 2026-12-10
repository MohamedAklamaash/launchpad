import fcntl
import json
import logging
import os
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path

import boto3
from api.cloud_providers.aws.authenticate import authenticate_infrastructure
from api.common import naming
from api.common.envs.application import app_config
from api.mock.aws_fixtures import (
    resolve_region,
    synthesize_database_outputs,
    synthesize_environment_outputs,
)
from api.models.database import Database
from api.models.environment import Environment
from api.models.infrastructure import Infrastructure
from api.models.infrastructure_certificate import InfrastructureCertificate
from api.services.cert_bootstrap import ensure_certificate
from api.services.eks_bootstrap import (
    EksBootstrapError,
    EksBootstrapTimeout,
    bootstrap_eks_environment,
    phase_marker,
)
from api.services.eks_teardown import cleanup_eks_orphans
from api.services.host_readiness import publish_host_readiness
from api.services.infrastructure import validate_aws_region, validate_vpc_cidr
from api.services.log_redaction import clip_head, clip_tail, redact_provisioning_text
from api.services.platform_dns.producer import request_dns_reconcile
from api.services.platform_dns.teardown import (
    delete_acm_certificate_after_listener_removed,
    request_and_await_dns_teardown,
)
from api.validators import validate_database_name, validate_eks_public_access_cidrs
from botocore.exceptions import ClientError
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from shared.aws.app_security_group import (
    app_security_group_name,
    get_or_create_app_security_group,
)
from shared.aws.cost_tags import TAG_INFRA_KEY
from shared.enums.orchestrator import ComputeType
from shared.mode import is_dev_mode

logger = logging.getLogger(__name__)

TF_MODULES_DIR = Path(__file__).resolve().parent.parent.parent / "infra" / "aws"
MAX_RETRIES = 3
MOCK_PROVISION_DELAY_SECONDS = 4
EKS_SUPPORTED_CLUSTER_VERSIONS = {"1.29", "1.30", "1.31"}
DEFAULT_EKS_CLUSTER_VERSION = "1.31"
MAX_LOG_CHARS = 256_000
MAX_ERROR_CHARS = 8_000

# `terraform output -json` fails transiently (state-lock contention, a network blip)
# far more often than `apply` itself, and unlike apply there is no destructive state to
# protect — retrying it inline, before falling back to the same failure handling as a
# failed apply, is safe. Delays are seconds to wait *before* each retry attempt, so
# len(...) + 1 is the total number of attempts made.
OUTPUT_FETCH_RETRY_DELAYS_SECONDS = (5, 10, 20)

# Fixed, allowlisted (see log_redaction._MARKER) sentence used whenever the output-fetch
# retries above are exhausted. Deliberately carries no interpolated terraform text: the
# raw diagnostic already went into Environment.logs via _capped_logs, so error_message —
# the field notifications and the dashboard surface — stays a value the redactor can
# never withhold.
# Written next to main.tf only when AWS_ENDPOINT_URL points every AWS call at a local
# emulator: its bare hostname cannot serve virtual-hosted S3 bucket names.
ENDPOINT_OVERRIDE_TF = 'provider "aws" {\n  s3_use_path_style = true\n}\n'

OUTPUT_FETCH_EXHAUSTED_MESSAGE = "could not read terraform outputs; reprovision to retry"

# Fixed, allowlisted (see log_redaction._MARKER's "Provisioning failed after" entry)
# sentence for a never-activated environment whose transient-error retries ran out (see
# _handle_provision_failure). The raw terraform/AWS error is a flat, unshaped string
# that the redactor usually can't classify and withholds outright — this sentence is
# what customers and notifications actually see; the raw detail still lands in
# Environment.logs via combined_logs below.
TRANSIENT_RETRIES_EXHAUSTED_MESSAGE = (
    f"Provisioning failed after {MAX_RETRIES + 1} attempts due to a temporary AWS or "
    "Terraform error. Reprovision to try again."
)

# R3 (security review): applied at every DESTROYED transition so a later re-provision (or
# a stale row that somehow gets touched again) never inherits a "TLS already patched"
# signal from a cluster/certificate pairing that no longer exists.
EKS_TLS_TEARDOWN_FIELDS = {
    "eks_ingress_tls_ready": False,
    "eks_ingress_tls_cert_arn": None,
    "eks_ingress_tls_patch_attempted_at": None,
}
_CREDENTIAL_KEYS = ("aws_access_key_id", "aws_secret_access_key", "aws_session_token")

# Live (non-terminal) statuses whose Database row still gets a module block emitted into
# generated config. DELETING/DELETED are excluded on purpose: omitting the block is what
# makes terraform plan the destroy for a DELETING row.
_LIVE_DB_STATUSES_FOR_CONFIG = ['PENDING', 'PROVISIONING', 'ACTIVE', 'ERROR']


def _capped_logs(*parts) -> str:
    """Join log fragments and clip to MAX_LOG_CHARS. Every write to Environment.logs
    goes through here.

    The cap used to be applied inline at each write site, and four of the seven sites
    forgot it — so a failing apply or destroy could persist an unbounded terraform blob
    into Postgres, and from there into every backup and replica. Routing all of them
    through one helper makes the bound structural instead of something each new write
    site has to remember.

    Keeps the tail: terraform puts the error at the end, which is the part worth having.
    None-tolerant so callers can pass `env.logs` directly.

    Redaction runs before truncation — the other order leaves raw secrets in the stored
    text whenever the cut lands inside one. The cut lands on a line the redactor
    classifies on its own, so the stored value stays a fixed point of the redactor.
    """
    return clip_tail(redact_provisioning_text("".join(part or "" for part in parts)).text, MAX_LOG_CHARS)


def _capped_error(*parts) -> str:
    """Every write of terraform- or exception-derived text to `error_message` goes
    through here. Every other write is a literal — `None` on a success or reprovision
    path, or one fixed sentence in `_save_outputs` — and carries nothing to redact.

    Each part is redacted and head-clipped on its own, then joined: the terraform error
    comes first and the worker's composed suffix ("Cleanup: WARNING: Manual cleanup
    required…") last, and a single head-slice over the whole string would drop that
    suffix — the one sentence in the record the customer must not miss. The bound is
    therefore `n * MAX_ERROR_CHARS + (n - 1)` for `n` parts, not `MAX_ERROR_CHARS`.
    """
    pieces = [clip_head(redact_provisioning_text(part).text, MAX_ERROR_CHARS) for part in parts if part]
    return "\n".join(piece for piece in pieces if piece)


class TerraformWorker:
    """Stateless Terraform worker with retry and proper error handling"""
    
    @staticmethod
    def _generate_unique_suffix(infra_id: str) -> str:
        """Generate unique suffix for resource names"""
        return naming.unique_suffix(infra_id)
    
    # IAM is eventually consistent: onboarding attaches LaunchpadDeploymentPolicy and the
    # callback enqueues provisioning seconds later, so the first calls on a freshly
    # onboarded account can be denied until the attachment propagates (~10-60s).
    IAM_PROPAGATION_RETRY_DELAYS = (5, 10, 15, 20, 30)

    @staticmethod
    def _ensure_backend_with_iam_retry(credentials: dict, region: str, account_id: str) -> tuple[str, str]:
        for delay in (*TerraformWorker.IAM_PROPAGATION_RETRY_DELAYS, None):
            try:
                return TerraformWorker._ensure_backend(credentials, region, account_id)
            except ClientError as e:
                if delay is None or e.response.get("Error", {}).get("Code") not in ("AccessDenied", "AccessDeniedException"):
                    raise
                logger.warning("State backend denied for account %s; retrying in %ss for IAM propagation",
                               account_id, delay)
                time.sleep(delay)

    @staticmethod
    def _ensure_backend(credentials: dict, region: str, account_id: str) -> tuple[str, str]:
        """Ensure S3 backend and DynamoDB lock table exist"""
        bucket = f"launchpad-tf-state-{account_id}-{region}"
        table = f"launchpad-tf-locks-{account_id}-{region}"

        if is_dev_mode(app_config.mode):
            logger.warning("MOCK backend ensure skipped in dev mode (no S3/DynamoDB)")
            return bucket, table

        s3 = boto3.client("s3", region_name=region, **credentials)
        dynamodb = boto3.client("dynamodb", region_name=region, **credentials)
        
        try:
            s3.head_bucket(Bucket=bucket)
            logger.info(f"S3 bucket {bucket} exists and is accessible")
        except s3.exceptions.ClientError as e:
            error_code = e.response.get('Error', {}).get('Code')
            if error_code in ['404', '403']:
                try:
                    logger.info(f"Attempting to create S3 bucket: {bucket}")
                    if region == "us-east-1":
                        s3.create_bucket(Bucket=bucket)
                    else:
                        s3.create_bucket(
                            Bucket=bucket,
                            CreateBucketConfiguration={"LocationConstraint": region}
                        )
                    s3.put_bucket_versioning(Bucket=bucket, VersioningConfiguration={"Status": "Enabled"})
                    s3.put_public_access_block(
                        Bucket=bucket,
                        PublicAccessBlockConfiguration={
                            "BlockPublicAcls": True,
                            "IgnorePublicAcls": True,
                            "BlockPublicPolicy": True,
                            "RestrictPublicBuckets": True
                        }
                    )
                    logger.info(f"Successfully created S3 bucket: {bucket}")
                except s3.exceptions.BucketAlreadyExists:
                    logger.info(f"S3 bucket {bucket} already exists globally")
                except s3.exceptions.BucketAlreadyOwnedByYou:
                    logger.info(f"S3 bucket {bucket} already owned by you")
                except Exception as create_error:
                    logger.error(f"Failed to create S3 bucket {bucket}: {create_error}")
                    if "BucketAlreadyExists" not in str(create_error) and "BucketAlreadyOwnedByYou" not in str(create_error):
                        raise
            else:
                raise
        
        try:
            dynamodb.describe_table(TableName=table)
            logger.info(f"DynamoDB table {table} exists")
        except dynamodb.exceptions.ResourceNotFoundException:
            try:
                logger.info(f"Creating DynamoDB table: {table}")
                dynamodb.create_table(
                    TableName=table,
                    KeySchema=[{"AttributeName": "LockID", "KeyType": "HASH"}],
                    AttributeDefinitions=[{"AttributeName": "LockID", "AttributeType": "S"}],
                    BillingMode="PAY_PER_REQUEST"
                )
                logger.info(f"Successfully created DynamoDB table: {table}")
            except Exception as e:
                if "ResourceInUseException" in str(e):
                    logger.info(f"DynamoDB table {table} is already being created or exists")
                else:
                    logger.error(f"Failed to create DynamoDB table: {e}")
                    raise
        
        return bucket, table
    
    @staticmethod
    def _plugin_cache_dir() -> Path:
        """Persistent provider cache (the AWS provider alone is ~200MB). Kept out of
        world-writable /tmp: Terraform trusts what is in it (see
        TF_PLUGIN_CACHE_MAY_BREAK_DEPENDENCY_LOCK_FILE below), so nobody else on the host
        may be able to plant a provider binary there."""
        cache = Path(os.environ.get(
            "LAUNCHPAD_TF_PLUGIN_CACHE_DIR",
            Path.home() / ".cache" / "launchpad" / "tf-plugin-cache",
        ))
        cache.mkdir(parents=True, exist_ok=True, mode=0o700)
        cache.chmod(0o700)
        return cache

    @staticmethod
    def _exec_tf(cmd: list, env_vars: dict, credentials: dict, infra_id: str, region: str, account_id: str,
                 compute_type: str = ComputeType.ECS_FARGATE, ensure_backend: bool = True) -> dict:
        """Execute terraform with proper logging and cleanup"""
        # A missing credential must never silently fall back to the AWS SDK's ambient
        # chain (IMDS, ~/.aws/credentials) — that chain can resolve to the platform's
        # own AWS identity, which can AssumeRole into every onboarded customer account.
        if not all(credentials.get(k) for k in _CREDENTIAL_KEYS):
            return TerraformWorker._tf_result(False, [], credentials,
                                              error="Missing AWS credentials for terraform execution")

        bucket = f"launchpad-tf-state-{account_id}-{region}"
        table = f"launchpad-tf-locks-{account_id}-{region}"
        if ensure_backend:
            bucket, table = TerraformWorker._ensure_backend_with_iam_retry(credentials, region, account_id)

        tf_config = TerraformWorker._generate_config(
            env_vars, infra_id, bucket, table, region, compute_type, account_id
        )

        work_dir = Path(f"/dev/shm/tf-{infra_id}")
        work_dir.mkdir(parents=True, exist_ok=True)

        plugin_cache_dir = TerraformWorker._plugin_cache_dir()

        logs = []

        endpoint_url = settings.AWS_ENDPOINT_URL

        try:
            (work_dir / "main.tf").write_text(tf_config)
            if endpoint_url:
                (work_dir / "launchpad_endpoint_override.tf").write_text(ENDPOINT_OVERRIDE_TF)

            import shutil
            for module in TF_MODULES_DIR.glob("modules/*"):
                if module.is_dir():
                    shutil.copytree(module, work_dir / "modules" / module.name, dirs_exist_ok=True)

            # Never pass the worker's own environment through: injected HCL can run a
            # local-exec provisioner, and **os.environ would hand it every platform
            # secret (JWT_SECRET, DB passwords, the platform's own AWS keys).
            env = {
                "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
                "HOME": os.environ.get("HOME", "/tmp"),
            }
            env.update({
                "AWS_ACCESS_KEY_ID": credentials.get("aws_access_key_id", ""),
                "AWS_SECRET_ACCESS_KEY": credentials.get("aws_secret_access_key", ""),
                "AWS_SESSION_TOKEN": credentials.get("aws_session_token", ""),
                "AWS_DEFAULT_REGION": region,
                "AWS_EC2_METADATA_DISABLED": "true",
                "AWS_SHARED_CREDENTIALS_FILE": "/dev/null",
                "AWS_CONFIG_FILE": "/dev/null",
                "TF_IN_AUTOMATION": "1",
                "TF_INPUT": "0",
                "TF_PLUGIN_CACHE_DIR": str(plugin_cache_dir),
                # Work dirs are fresh and carry no .terraform.lock.hcl, so without this
                # Terraform ignores the cache, re-downloads every provider, and rewrites
                # the cached binary, failing with "text file busy" while another run is
                # executing it. Safe to trust: the cache is private to this user (0700)
                # and was filled only by Terraform's own verified downloads.
                "TF_PLUGIN_CACHE_MAY_BREAK_DEPENDENCY_LOCK_FILE": "true",
            })
            init_cmd = ["terraform", "init", "-no-color", "-input=false"]
            if endpoint_url:
                env["AWS_ENDPOINT_URL"] = endpoint_url
                init_cmd.append("-backend-config=use_path_style=true")
            
            # Terraform's plugin cache is not safe for concurrent use: two inits filling
            # an empty cache at once fail with "Failed to install provider" (seen with two
            # nukes started together). Serialize init across every worker process on
            # this host; plan/apply/destroy only read the installed providers.
            with open(plugin_cache_dir / ".init.lock", "w") as init_lock:
                fcntl.flock(init_lock, fcntl.LOCK_EX)
                init_result = subprocess.run(
                    init_cmd,
                    cwd=work_dir,
                    capture_output=True,
                    text=True,
                    env=env,
                    check=False
                )
            logs.append(f"[INIT]\n{init_result.stdout}\n{init_result.stderr}")

            if init_result.returncode != 0:
                return TerraformWorker._tf_result(False, logs, credentials, error=init_result.stderr)

            result = subprocess.run(
                cmd,
                cwd=work_dir,
                capture_output=True,
                text=True,
                env=env,
                check=False
            )
            logs.append(f"[COMMAND]\n{result.stdout}\n{result.stderr}")

            if result.returncode != 0:
                return TerraformWorker._tf_result(False, logs, credentials, error=result.stderr)

            return TerraformWorker._tf_result(True, logs, credentials, output=result.stdout)

        except Exception as e:
            error_msg = f"Terraform execution failed: {e!s}"
            logs.append(f"[ERROR] {error_msg}")
            return TerraformWorker._tf_result(False, logs, credentials, error=error_msg)

        finally:
            import shutil
            shutil.rmtree(work_dir, ignore_errors=True)

    @staticmethod
    def _tf_result(success: bool, logs: list, credentials: dict, *,
                   error: str | None = None, output: str | None = None) -> dict:
        """The only way out of `_exec_tf`. Raw terraform text never leaves it: `transient`
        is classified on the raw stderr here, then `logs`/`error` are scrubbed of the
        exact STS values terraform ran with and allowlist-redacted. `output` stays raw —
        it is `terraform output -json`, parsed by `_save_outputs`, never persisted."""
        secrets = [credentials.get(k, "") for k in _CREDENTIAL_KEYS]
        result = {
            "success": success,
            "transient": TerraformWorker._is_transient_error(error or ""),
            "logs": redact_provisioning_text("\n".join(logs), secrets=secrets).text,
        }
        if error is not None:
            result["error"] = redact_provisioning_text(error, secrets=secrets).text
        if output is not None:
            result["output"] = output
        return result
    
    @staticmethod
    def _ensure_app_security_group(credentials: dict, region: str, vpc_id: str, infra_id: str) -> str:
        """Get-or-create the per-infra Fargate app SG so its id exists before a DB module's
        ingress rule can reference it — for both a brand-new and an already-provisioned env."""
        ec2 = boto3.client(
            "ec2", region_name=region,
            aws_access_key_id=credentials.get("aws_access_key_id"),
            aws_secret_access_key=credentials.get("aws_secret_access_key"),
            aws_session_token=credentials.get("aws_session_token"),
        )
        return get_or_create_app_security_group(ec2, infra_id, vpc_id)

    @staticmethod
    def _db_module_blocks(infra_id: str, env_name: str, app_sg_id: str, skip_final_snapshot: bool = False) -> str:
        """One Terraform module block (+ outputs) per live Database row for this
        environment. A row not included here (DELETING/DELETED) has no module block, so
        terraform plans its destroy on the next apply.

        `skip_final_snapshot` is only ever True for a Nuke infrastructure run (see
        TerraformWorker.destroy's `nuke` kwarg) — the product decision there is no final
        snapshot, plus deleting any pre-existing one. A plain destroy always takes the
        default (False), unchanged from before this parameter existed.
        """
        live_dbs = TerraformWorker._live_dbs_for_infra(infra_id)
        skip_final_snapshot_hcl = "true" if skip_final_snapshot else "false"

        blocks = []
        for db in live_dbs:
            # Defense-in-depth: re-check at the interpolation sink, not just the create-time
            # API boundary — a row written before this check existed must not still reach here.
            validate_database_name(db.name)
            mod = db.module_name()

            if db.engine in ("postgres", "mysql"):
                blocks.append(f"""
module "{mod}" {{
  source                    = "./modules/rds"
  environment                = "{env_name}"
  engine                     = "{db.engine}"
  engine_version              = "{db.engine_version}"
  instance_class              = "{db.instance_class}"
  allocated_storage           = {db.allocated_storage}
  db_name                     = "{db.name}"
  vpc_id                      = module.vpc.vpc_id
  private_subnet_ids          = module.vpc.private_subnet_ids
  app_security_group_id       = "{app_sg_id}"
  final_snapshot_identifier   = "{db.final_snapshot_id}"
  skip_final_snapshot         = {skip_final_snapshot_hcl}

  depends_on = [module.vpc]
}}

output "{mod}_endpoint" {{ value = module.{mod}.endpoint }}
output "{mod}_port" {{ value = module.{mod}.port }}
output "{mod}_secret_arn" {{ value = module.{mod}.secret_arn }}
""")
            elif db.engine == "redis":
                blocks.append(f"""
module "{mod}" {{
  source                    = "./modules/elasticache"
  environment                = "{env_name}"
  engine_version              = "{db.engine_version}"
  node_type                   = "{db.instance_class}"
  db_name                     = "{db.name}"
  vpc_id                      = module.vpc.vpc_id
  private_subnet_ids          = module.vpc.private_subnet_ids
  app_security_group_id       = "{app_sg_id}"

  depends_on = [module.vpc]
}}

output "{mod}_endpoint" {{ value = module.{mod}.endpoint }}
output "{mod}_port" {{ value = module.{mod}.port }}
output "{mod}_secret_arn" {{ value = module.{mod}.secret_arn }}
""")
            elif db.engine == "docdb":
                blocks.append(f"""
module "{mod}" {{
  source                    = "./modules/docdb"
  environment                = "{env_name}"
  engine_version              = "{db.engine_version}"
  instance_class              = "{db.instance_class}"
  allocated_storage           = {db.allocated_storage}
  db_name                     = "{db.name}"
  vpc_id                      = module.vpc.vpc_id
  private_subnet_ids          = module.vpc.private_subnet_ids
  app_security_group_id       = "{app_sg_id}"
  final_snapshot_identifier   = "{db.final_snapshot_id}"
  skip_final_snapshot         = {skip_final_snapshot_hcl}

  depends_on = [module.vpc]
}}

output "{mod}_endpoint" {{ value = module.{mod}.endpoint }}
output "{mod}_port" {{ value = module.{mod}.port }}
output "{mod}_secret_arn" {{ value = module.{mod}.secret_arn }}
""")
        return "\n".join(blocks)

    @staticmethod
    def _live_dbs_for_infra(infra_id: str):
        """Live Database rows for infra_id, or empty if infra_id isn't a real UUID (a
        few worker tests exercise `_exec_tf` in isolation with a synthetic id)."""
        try:
            uuid.UUID(str(infra_id))
        except (ValueError, AttributeError, TypeError):
            return Database.objects.none()
        return Database.objects.filter(
            environment__infrastructure_id=infra_id,
            status__in=_LIVE_DB_STATUSES_FOR_CONFIG,
        )

    @staticmethod
    def _db_secret_arn_refs(infra_id: str) -> str:
        """HCL list literal of `module.<db>.secret_arn` references, for the exec-role
        policy's `db_secret_arns` variable. A direct module-output reference (not a
        precomputed ARN string) since RDS/DocDB secret ARNs only exist post-apply."""
        refs = [f"module.{db.module_name()}.secret_arn" for db in TerraformWorker._live_dbs_for_infra(infra_id)]
        return "[" + ", ".join(refs) + "]"

    @staticmethod
    def _generate_config(vars: dict, infra_id: str, bucket: str, table: str, region: str,
                         compute_type: str, account_id: str) -> str:
        if compute_type == ComputeType.EKS:
            return TerraformWorker._generate_config_eks(vars, infra_id, bucket, table, region, account_id)
        return TerraformWorker._generate_config_ecs(vars, infra_id, bucket, table, region, account_id)

    @staticmethod
    def _validate_certificate_arn(cert_arn: str, region: str, account_id: str | None) -> None:
        """certificate_arn is a new f-string interpolation sink (modules/alb's 443
        listener) — validated here exactly like the EKS account_id/cluster_version sinks
        above, bound to the infra's own region+account so a hostile or cross-account ARN
        can never be planted in generated HCL."""
        if not account_id or not re.fullmatch(r"\d{12}", str(account_id)):
            raise ValueError(f"certificate_arn requires a 12-digit account_id, got {account_id!r}")
        pattern = rf"arn:aws:acm:{re.escape(region)}:{re.escape(str(account_id))}:certificate/[0-9a-fA-F-]{{36}}"
        if not re.fullmatch(pattern, str(cert_arn)):
            raise ValueError(
                f"certificate_arn {cert_arn!r} is not a valid ACM certificate ARN for "
                f"region {region!r} account {account_id!r}"
            )

    @staticmethod
    def _generate_config_ecs(vars: dict, infra_id: str, bucket: str, table: str, region: str,
                             account_id: str | None = None) -> str:
        """Generate Terraform config with unique resource names.

        `enable_https`/`certificate_arn` in `vars` are the only F1b part 2 addition to this
        builder's inputs, and both default to unset — the module "alb" block and output
        list are byte-identical to the pre-TLS generator when they are absent (pinned by
        test_ecs_config_is_string_identical_to_golden). Never sourced from anywhere but the
        caller (provision(), reading InfrastructureCertificate.tls_status == ISSUED) —
        never from customer-controllable `vars`.
        """
        env_name = naming.environment_name(infra_id)
        db_blocks = TerraformWorker._db_module_blocks(
            infra_id, env_name, vars.get("db_app_sg_id", ""), skip_final_snapshot=bool(vars.get("skip_final_snapshot", False)),
        )
        db_secret_arns = TerraformWorker._db_secret_arn_refs(infra_id)

        alb_extra_vars = ""
        https_output = ""
        certificate_arn = vars.get("certificate_arn")
        if vars.get("enable_https") and certificate_arn:
            TerraformWorker._validate_certificate_arn(certificate_arn, region, account_id)
            alb_extra_vars = f'\n  enable_https           = true\n  certificate_arn        = "{certificate_arn}"'
            https_output = '\noutput "https_listener_arn" { value = module.alb.https_listener_arn }'

        return f"""
terraform {{
  backend "s3" {{
    bucket         = "{bucket}"
    key            = "infra/{infra_id}/terraform.tfstate"
    region         = "{region}"
    dynamodb_table = "{table}"
    encrypt        = true
  }}
  required_providers {{
    aws = {{
      source  = "hashicorp/aws"
      version = ">=5.13,<6.0"
    }}
    random = {{
      source  = "hashicorp/random"
      version = ">=3.6,<4.0"
    }}
  }}
}}

provider "aws" {{
  region = {json.dumps(str(vars.get('aws_region', 'us-west-2')))}
  
  default_tags {{
    tags = {{
      Environment        = "{env_name}"
      InfraID            = "{infra_id}"
      "{TAG_INFRA_KEY}"  = "{infra_id}"
      ManagedBy          = "launchpad"
      Owner              = "{vars.get('owner', 'unknown')}"
    }}
  }}
}}

module "vpc" {{
  source      = "./modules/vpc"
  environment = "{env_name}"
  vpc_cidr    = "{vars.get('vpc_cidr', '10.0.0.0/16')}"
}}

module "iam" {{
  source          = "./modules/iam"
  environment     = "{env_name}"
  db_secret_arns  = {db_secret_arns}
}}

module "ecs" {{
  source             = "./modules/ecs"
  environment        = "{env_name}"
  vpc_id             = module.vpc.vpc_id
  private_subnet_ids = module.vpc.private_subnet_ids
  
  depends_on = [module.vpc]
}}

module "alb" {{
  source                 = "./modules/alb"
  environment            = "{env_name}"
  vpc_id                 = module.vpc.vpc_id
  public_subnet_ids      = module.vpc.public_subnet_ids
  alb_security_group_id  = module.vpc.alb_security_group_id{alb_extra_vars}
  
  depends_on = [module.vpc]
}}

module "ecr" {{
  source      = "./modules/ecr"
  environment = "{env_name}"
}}

output "vpc_id" {{ value = module.vpc.vpc_id }}
output "cluster_arn" {{ value = module.ecs.cluster_arn }}
output "alb_arn" {{ value = module.alb.alb_arn }}
output "alb_dns" {{ value = module.alb.alb_dns }}
output "target_group_arn" {{ value = module.alb.target_group_arn }}
output "ecr_repository_url" {{ value = module.ecr.repository_url }}
output "ecs_task_execution_role_arn" {{ value = module.iam.ecs_task_execution_role_arn }}
output "alb_security_group_id" {{ value = module.vpc.alb_security_group_id }}{https_output}
{db_blocks}"""

    @staticmethod
    def _generate_config_eks(vars: dict, infra_id: str, bucket: str, table: str, region: str,
                             account_id: str) -> str:
        # Must stay identical to what eks_teardown resolves the cluster by; a divergent
        # copy here makes the orphan reap take its "cluster absent" branch against a
        # cluster that is still live.
        env_name = naming.environment_name(infra_id)

        if not re.fullmatch(r"\d{12}", str(account_id)):
            raise ValueError(f"account_id must be a 12-digit AWS account id, got {account_id!r}")

        cluster_version = str(vars.get("cluster_version", DEFAULT_EKS_CLUSTER_VERSION))
        if cluster_version not in EKS_SUPPORTED_CLUSTER_VERSIONS:
            raise ValueError(
                f"Unsupported EKS cluster_version {cluster_version!r}; "
                f"allowed: {sorted(EKS_SUPPORTED_CLUSTER_VERSIONS)}"
            )
        # Shared with core/settings.py's startup check (api.validators is Django-free, so
        # both call the same function instead of drifting inline copies).
        validate_eks_public_access_cidrs(settings.EKS_PUBLIC_ACCESS_CIDRS)
        public_access_cidrs = list(settings.EKS_PUBLIC_ACCESS_CIDRS)
        provisioner_role_arn = f"arn:aws:iam::{account_id}:role/LaunchpadDeploymentRole"

        return f"""
terraform {{
  backend "s3" {{
    bucket         = "{bucket}"
    key            = "infra/{infra_id}/terraform.tfstate"
    region         = "{region}"
    dynamodb_table = "{table}"
    encrypt        = true
  }}
  required_providers {{
    aws = {{
      source  = "hashicorp/aws"
      version = ">= 5.79"
    }}
  }}
}}

provider "aws" {{
  region = {json.dumps(str(vars.get('aws_region', 'us-west-2')))}

  default_tags {{
    tags = {{
      Environment        = "{env_name}"
      InfraID            = "{infra_id}"
      "{TAG_INFRA_KEY}"  = "{infra_id}"
      ManagedBy          = "launchpad"
      Owner              = "{vars.get('owner', 'unknown')}"
    }}
  }}
}}

module "vpc" {{
  source                 = "./modules/vpc"
  environment            = "{env_name}"
  vpc_cidr               = {json.dumps(str(vars.get('vpc_cidr', '10.0.0.0/16')))}
  enable_elb_subnet_tags = true
}}

module "iam" {{
  source      = "./modules/iam"
  environment = "{env_name}"
}}

module "eks" {{
  source               = "./modules/eks"
  environment          = "{env_name}"
  cluster_name         = "{env_name}"
  cluster_version      = "{cluster_version}"
  subnet_ids           = module.vpc.private_subnet_ids
  public_access_cidrs  = {json.dumps(public_access_cidrs)}
  provisioner_role_arn = "{provisioner_role_arn}"

  depends_on = [module.vpc]
}}

module "ecr" {{
  source      = "./modules/ecr"
  environment = "{env_name}"
}}

output "vpc_id" {{ value = module.vpc.vpc_id }}
output "cluster_arn" {{ value = module.eks.cluster_arn }}
output "cluster_name" {{ value = module.eks.cluster_name }}
output "cluster_endpoint" {{ value = module.eks.cluster_endpoint }}
output "ecr_repository_url" {{ value = module.ecr.repository_url }}
"""

    @staticmethod
    def _is_transient_error(error: str) -> bool:
        """Check if error is transient and retryable.

        State-lock contention (someone else's apply/output-read holding the DynamoDB
        lock row, or the lock table itself being throttled) is transient the same way a
        network blip is: retrying without doing anything destructive is always safe, and
        a first provision must never take the destroy-rollback path over a lock it just
        needs to wait out.
        """
        transient_patterns = [
            "RequestLimitExceeded",
            "Throttling",
            "ServiceUnavailable",
            "InternalError",
            "connection",
            "timeout",
            "timed out",
            "TooManyRequests",
            "ResourceInUseException",
            # Terraform state-lock contention (DynamoDB-backed backend) — covers both
            # "Error acquiring the state lock" and a bare lock-table condition failure.
            "state lock",
            "conditionalcheckfailedexception",
            # Lock-table throttling — "Throttling" above already covers ThrottlingException.
            "provisionedthroughputexceededexception",
            # "connection"/"timeout" above already cover connection resets and i/o/TLS
            # handshake timeouts; this one is a distinct Go http client failure shape.
            "requesterror: send request failed",
        ]
        return any(pattern.lower() in error.lower() for pattern in transient_patterns)
    
    @staticmethod
    def _mock_provision(infra_id: str, infra: Infrastructure):
        with transaction.atomic():
            env = Environment.objects.select_for_update().get(infrastructure_id=infra_id)
            is_update = env.first_activated_at is not None
            env.status = "UPDATING" if is_update else "PROVISIONING"
            env.save(update_fields=['status'])

        logger.warning(
            "MOCK provisioning infrastructure in dev mode (no terraform, no AWS)",
            extra={"infra_id": str(infra_id), "is_mock": True},
        )
        time.sleep(MOCK_PROVISION_DELAY_SECONDS)

        region = resolve_region(infra)
        outputs = synthesize_environment_outputs(infra, region, infra.compute_type)
        # Dev mode skips the real EC2 boto3 call for the app SG — synthesize a
        # deterministic id so the DB rows still get a host/port/secret_arn to display.
        live_dbs = list(Database.objects.filter(
            environment_id=env.id, status__in=_LIVE_DB_STATUSES_FOR_CONFIG
        ))
        account_id = infra.code or "mock"
        for db in live_dbs:
            outputs.update(synthesize_database_outputs(db, region=region, account_id=account_id))

        # F1b part 3a mock end-to-end: mirror the real provision()'s "443 applied only once
        # ACM has ISSUED" gate. ECS synthesizes the listener ARN terraform would have
        # produced; EKS has no terraform output for this at all (Ingress class patch, not a
        # module output) so the readiness flag is set directly — mock never runs real k8s
        # calls (eks_bootstrap.bootstrap_eks_environment already refuses mock outright).
        issued_cert = InfrastructureCertificate.objects.filter(
            infrastructure_id=infra_id, tls_status=InfrastructureCertificate.TLS_ISSUED,
        ).first()
        if issued_cert is not None and issued_cert.cert_arn:
            if infra.compute_type == ComputeType.EKS:
                Environment.objects.filter(id=env.id).update(eks_ingress_tls_ready=True)
            else:
                outputs["https_listener_arn"] = (
                    f"arn:aws:elasticloadbalancing:{region}:{account_id}:listener/app/"
                    f"mock-{infra_id}/https"
                )

        TerraformWorker._save_outputs(
            infra_id,
            {"logs": "[MOCK] synthesized environment outputs", "outputs": outputs},
            tf_vars={}, credentials={}, region=region, account_id=infra.code or "mock",
            compute_type=infra.compute_type,
            mock_outputs=outputs,
        )
        logger.info(f"MOCK infrastructure {infra_id} provisioned successfully")

    @staticmethod
    def provision(infra_id: str, retry_count: int = 0):
        """Provision infrastructure with retry logic"""
        dev_mode = is_dev_mode(app_config.mode)
        try:
            infra = Infrastructure.objects.get(id=infra_id)
            if infra.is_mock and not dev_mode:
                raise ValueError("Refusing to provision a mock infrastructure outside dev mode")
            if dev_mode and not infra.is_mock:
                raise ValueError("Refusing mock provisioning against a real infrastructure")

            # Defense in depth (B1): dns_teardown_requested_at and exited_at (F6) are both
            # monotonic and one-way — once set they never clear (see
            # Infrastructure.mark_dns_teardown_requested and the exit_export "never
            # cleared" field docs) — and DESTROYING/DESTROYED mean a destroy is in flight
            # or already finished. exited_at is checked belt-and-suspenders: complete_exit
            # always sets dns_teardown_requested_at first, so this should already be
            # implied, but an exited infra is exactly the case this guard exists for. The
            # primary guard against a background trigger (the TLS ISSUED re-check)
            # resurrecting a torn-down infra lives at that trigger (run_worker.py's
            # _cert_recheck_eligible); this is the backstop for any other caller that
            # might enqueue a provision here.
            env_status = Environment.objects.filter(
                infrastructure_id=infra_id,
            ).values_list('status', flat=True).first()
            if (
                infra.dns_teardown_requested_at is not None
                or infra.exited_at is not None
                or env_status in ('DESTROYING', 'DESTROYED')
            ):
                logger.warning(
                    f"Refusing to provision {infra_id}: dns_teardown_requested_at="
                    f"{infra.dns_teardown_requested_at!r}, exited_at={infra.exited_at!r}, "
                    f"environment status={env_status!r}"
                )
                return

            if infra.is_mock:
                # ACTIVE no longer short-circuits: a DB create/delete on an already-active
                # mock infra legitimately re-enqueues provision() to reconcile the new
                # module set. The only thing that decides PROVISIONING vs UPDATING is
                # first_activated_at (never current status — see _mock_provision).
                authenticate_infrastructure(infra)
                infra.refresh_from_db()
                TerraformWorker._mock_provision(infra_id, infra)
                return

            with transaction.atomic():
                env = Environment.objects.select_for_update().get(infrastructure_id=infra_id)
                # Keyed on first_activated_at, not current status: a reaped run's status may
                # already read UPDATING/PROVISIONING rather than the ACTIVE it started from,
                # and stomping it to PROVISIONING here would erase the UPDATING marker the
                # rollback gate below depends on.
                is_update = env.first_activated_at is not None
                env.status = "UPDATING" if is_update else "PROVISIONING"
                env.retry_count = retry_count
                env.save(update_fields=['status', 'retry_count'])

            credentials = authenticate_infrastructure(infra)
            infra.refresh_from_db()

            metadata = infra.metadata or {}
            # Re-validate at the interpolation sink, not just the create-time boundary —
            # a row written before this check existed must not still reach _generate_config.
            if metadata.get("aws_region") is not None:
                validate_aws_region(metadata["aws_region"])
            if metadata.get("vpc_cidr") is not None:
                validate_vpc_cidr(metadata["vpc_cidr"])
            region = metadata.get("aws_region", "us-west-2")
            account_id = infra.code or "default"
            compute_type = infra.compute_type

            # A live database needs the per-infra app SG to exist before its ingress rule
            # can reference it. Only touched when there's actually a DB to reconcile — a
            # plain env provision/reprovision with no databases never calls EC2.
            db_app_sg_id = ""
            live_db_count = Database.objects.filter(
                environment_id=env.id, status__in=_LIVE_DB_STATUSES_FOR_CONFIG
            ).count()
            # Also gated on compute_type: managed databases are ECS-only, and the app SG
            # is the Fargate task security group. A database row written against an EKS
            # infrastructure before that gate existed would otherwise have us create a
            # Fargate SG in a cluster VPC that nothing will ever attach it to.
            if live_db_count and env.vpc_id and compute_type == ComputeType.ECS_FARGATE:
                db_app_sg_id = TerraformWorker._ensure_app_security_group(
                    credentials, region, env.vpc_id, str(infra_id)
                )

            tf_vars = {
                "environment": f"cli-{infra_id}",
                "owner": str(infra.user_id),
                "project": "launchpad-infra",
                "aws_region": region,
                "vpc_cidr": metadata.get("vpc_cidr", "10.0.0.0/16"),
                "cluster_version": metadata.get("cluster_version", DEFAULT_EKS_CLUSTER_VERSION),
                "db_app_sg_id": db_app_sg_id,
            }

            # F1b part 2: the 443 listener is applied only once ACM has actually ISSUED a
            # certificate — never speculatively. ECS-only; EKS applies TLS via the Ingress
            # class patch (eks_bootstrap.py), not this terraform config.
            if compute_type == ComputeType.ECS_FARGATE:
                issued_cert = InfrastructureCertificate.objects.filter(
                    infrastructure_id=infra_id, tls_status=InfrastructureCertificate.TLS_ISSUED,
                ).first()
                if issued_cert is not None and issued_cert.cert_arn:
                    tf_vars["enable_https"] = True
                    tf_vars["certificate_arn"] = issued_cert.cert_arn

            logger.info(f"Running terraform apply for {infra_id}")
            result = TerraformWorker._exec_tf(
                ["terraform", "apply", "-auto-approve", "-no-color", "-input=false"],
                tf_vars, credentials, str(infra_id), region, account_id, compute_type
            )
            
            if not result["success"]:
                TerraformWorker._handle_provision_failure(infra_id, result, tf_vars, credentials, region, account_id, retry_count, compute_type)
                return

            if compute_type == ComputeType.EKS:
                result["logs"] = result.get("logs", "") + "\n" + phase_marker("apply")

            try:
                outputs_saved = TerraformWorker._save_outputs(
                    infra_id, result, tf_vars, credentials, region, account_id, compute_type,
                    retry_count=retry_count,
                )
            except EksBootstrapTimeout as e:
                TerraformWorker._handle_provision_failure(
                    infra_id,
                    {"error": str(e), "transient": False,
                     "logs": result.get("logs", "") + "\n" + e.logs},
                    tf_vars, credentials, region, account_id, MAX_RETRIES, compute_type
                )
                return
            except EksBootstrapError as e:
                TerraformWorker._handle_provision_failure(
                    infra_id,
                    {"error": str(e), "transient": False,
                     "logs": result.get("logs", "") + "\n" + e.logs},
                    tf_vars, credentials, region, account_id, retry_count, compute_type
                )
                return
            if outputs_saved:
                logger.info(f"Infrastructure {infra_id} provisioned successfully")
            else:
                logger.warning(f"Infrastructure {infra_id} applied but outputs could not be saved")

        except Exception as e:
            logger.error(f"Provisioning failed for {infra_id}: {redact_provisioning_text(str(e)).text}",
                         exc_info=False)
            # An environment that has ever activated must not be reported dead over an
            # error that happened before any destructive step ran (e.g. AssumeRole
            # failing on a reprovision) — restore it instead of flipping to ERROR.
            env = Environment.objects.filter(infrastructure_id=infra_id).first()
            with transaction.atomic():
                if env is not None and env.first_activated_at is not None:
                    message = _capped_error(f"Update failed: {e!s}")
                    Environment.objects.filter(infrastructure_id=infra_id).update(
                        status="ACTIVE", error_message=message
                    )
                    Database.objects.filter(
                        environment=env, status__in=['PENDING', 'PROVISIONING', 'DELETING']
                    ).update(status='ERROR', error_message=message)
                else:
                    Environment.objects.filter(infrastructure_id=infra_id).update(
                        status="ERROR", error_message=_capped_error(str(e))
                    )
    
    @staticmethod
    def _handle_provision_failure(infra_id, result, tf_vars, credentials, region, account_id, retry_count,
                                  compute_type=ComputeType.ECS_FARGATE):
        """Handle provision failure with retry or rollback"""
        error = result.get("error", "Unknown error")
        logs = result.get("logs", "")
        
        logger.error(f"Terraform apply failed for {infra_id}: {error}")

        # Transient errors get their normal retry regardless of activation state — the
        # retry path never destroys anything, so there is nothing to gate here.
        if result["transient"] and retry_count < MAX_RETRIES:
            logger.warning(f"Transient error, will retry (attempt {retry_count + 1}/{MAX_RETRIES})")
            with transaction.atomic():
                Environment.objects.filter(infrastructure_id=infra_id).update(
                    logs=_capped_logs(logs), error_message=_capped_error(f"Retry {retry_count + 1}: {error}")
                )
            from api.services.infra_queue import InfraQueue
            InfraQueue.release_lock(str(infra_id))
            InfraQueue.enqueue_provision(str(infra_id), retry_count=retry_count + 1)
            return

        # Permanent failure from here: an environment that has ever gone ACTIVE has live
        # resources serving traffic — the rollback-destroy below would tear them down.
        # Return it to last-known-good instead.
        env = Environment.objects.get(infrastructure_id=infra_id)
        if env.first_activated_at is not None:
            logger.error(f"Provision failed for previously-activated {infra_id}; keeping ACTIVE, skipping destroy")
            with transaction.atomic():
                Environment.objects.filter(infrastructure_id=infra_id).update(
                    status="ACTIVE",
                    logs=_capped_logs(env.logs, "\n[FAILED UPDATE]\n", logs),
                    error_message=_capped_error(f"Update failed; environment restored to ACTIVE: {error}"),
                )
                # Rows mid-flight in this apply have no confirmed outcome — never leave
                # them silently stuck; ERROR is retryable (create again, or delete works
                # from ERROR too).
                Database.objects.filter(
                    environment=env, status__in=['PENDING', 'PROVISIONING', 'DELETING']
                ).update(status='ERROR', error_message=_capped_error(f"Update failed: {error}"))
            return

        logger.error(f"Permanent failure, triggering destroy for {infra_id}")
        # request_dns_reconcile only — NOT request_and_await_dns_teardown, which also sets
        # the monotonic dns_teardown_requested_at marker. This infra never activated, so it
        # has no DNS state to tear down (edge requires a successful apply that set
        # alb_dns), and the Infrastructure row survives this branch (parked in ERROR, not
        # deleted) — a later retry that re-provisions it from ERROR must still be able to
        # get DNS, which a "torn down forever" marker would permanently block.
        try:
            request_dns_reconcile(infra_id, coalesce=False)
        except Exception:
            logger.warning(f"platform DNS reconcile request failed for {infra_id} (non-fatal)", exc_info=True)
        if compute_type == ComputeType.EKS:
            try:
                reap_logs = cleanup_eks_orphans(Infrastructure.objects.get(id=infra_id), credentials=credentials)
                if reap_logs:
                    logs += "\n" + reap_logs
            except Exception as e:
                logger.warning(f"EKS orphan reap before rollback destroy failed (non-fatal): {e}")
        destroy_result = TerraformWorker._exec_tf(
            ["terraform", "destroy", "-auto-approve", "-no-color", "-input=false"],
            tf_vars, credentials, str(infra_id), region, account_id, compute_type
        )
        
        if destroy_result["success"]:
            logger.info(f"Successfully destroyed resources for failed infrastructure {infra_id}")
            cleanup_status = "All resources were destroyed."
        else:
            logger.error(f"Failed to destroy resources for {infra_id}: {destroy_result.get('error')}")
            cleanup_status = f"WARNING: Cleanup failed. Manual cleanup required in AWS account. Error: {destroy_result.get('error', 'Unknown')}"
        
        combined_logs = _capped_logs(logs, "\n[DESTROY]\n", destroy_result.get("logs", ""))
        # A transient error only ever reaches this destroy-rollback branch once its
        # retries are exhausted (see the early-return above) — its raw text is a flat,
        # unshaped string the redactor can't classify and withholds outright. Swap in
        # the fixed, always-legible TRANSIENT_RETRIES_EXHAUSTED_MESSAGE for error_message
        # in that case; the raw error and cleanup outcome stay in combined_logs above. A
        # non-transient (immediately permanent) error keeps its existing message.
        error_message = (
            _capped_error(TRANSIENT_RETRIES_EXHAUSTED_MESSAGE) if result["transient"]
            else _capped_error(error, f"Cleanup: {cleanup_status}")
        )
        with transaction.atomic():
            Environment.objects.filter(infrastructure_id=infra_id).update(
                status="ERROR", logs=combined_logs, error_message=error_message,
            )
    
    @staticmethod
    def _reconcile_databases(env: Environment, outputs: dict) -> list:
        """Update every non-DELETED Database row for this environment against a
        successful apply's outputs, and return the {id,name,engine,host,port,secret_arn,
        status} list to publish on environment.updated v3. Must run inside the same
        transaction as the environment save that calls it.

        A DELETING row has no module block in the generated config (see
        `_db_module_blocks`), so a successful apply means terraform already destroyed it
        — mark it DELETED. Any other row gets its host/port/secret_arn refreshed from
        this apply's outputs; one apply can satisfy several PENDING rows at once.
        """
        payload = []
        for db in Database.objects.select_for_update().filter(environment=env).exclude(status='DELETED'):
            if db.status == 'DELETING':
                db.status = 'DELETED'
                db.host = None
                db.port = None
                db.save(update_fields=['status', 'host', 'port', 'updated_at'])
                continue

            mod = db.module_name()
            endpoint = outputs.get(f"{mod}_endpoint", {}).get("value")
            if endpoint:
                db.host = endpoint
                port = outputs.get(f"{mod}_port", {}).get("value")
                db.port = int(port) if port is not None else db.port
                db.secret_arn = outputs.get(f"{mod}_secret_arn", {}).get("value")
                db.status = 'ACTIVE'
                db.error_message = None
                db.save(update_fields=['host', 'port', 'secret_arn', 'status', 'error_message', 'updated_at'])
            elif db.status not in ('ACTIVE',):
                # Row was PENDING/PROVISIONING and its module produced no output — the
                # apply succeeded overall but this specific resource didn't come up.
                db.status = 'ERROR'
                db.error_message = 'Apply succeeded but produced no output for this database'
                db.save(update_fields=['status', 'error_message', 'updated_at'])

            payload.append({
                'id': str(db.id), 'name': db.name, 'engine': db.engine,
                'host': db.host, 'port': db.port, 'secret_arn': db.secret_arn,
                'status': db.status,
            })
        return payload

    @staticmethod
    def _fetch_outputs_with_retry(tf_vars, credentials, infra_id, region, account_id, compute_type):
        """Retry `terraform output -json` with a short backoff before giving up — see
        OUTPUT_FETCH_RETRY_DELAYS_SECONDS. The caller (`_save_outputs`) must never treat
        a final failure here as success."""
        total_attempts = len(OUTPUT_FETCH_RETRY_DELAYS_SECONDS) + 1
        for attempt in range(1, total_attempts + 1):
            output_result = TerraformWorker._exec_tf(
                ["terraform", "output", "-json"],
                tf_vars, credentials, str(infra_id), region, account_id, compute_type
            )
            if output_result["success"] or attempt == total_attempts:
                return output_result
            delay = OUTPUT_FETCH_RETRY_DELAYS_SECONDS[attempt - 1]
            logger.warning(
                f"terraform output -json failed for {infra_id} (attempt {attempt}/{total_attempts}), "
                f"retrying in {delay}s: {output_result.get('error')}"
            )
            time.sleep(delay)

    @staticmethod
    def _save_outputs(infra_id, apply_result, tf_vars, credentials, region, account_id,
                      compute_type=ComputeType.ECS_FARGATE, mock_outputs=None, retry_count=0) -> bool:
        """Get terraform outputs and save to database. Returns whether outputs were
        actually read and saved — callers must not report the provision as successful
        when this is False, even though the preceding `terraform apply` succeeded."""
        if mock_outputs is not None:
            output_result = {
                "success": True,
                "output": json.dumps({k: {"value": v} for k, v in mock_outputs.items()}),
                "logs": "[MOCK OUTPUT] synthesized",
            }
        else:
            output_result = TerraformWorker._fetch_outputs_with_retry(
                tf_vars, credentials, infra_id, region, account_id, compute_type
            )

        if output_result["success"]:
            outputs = json.loads(output_result["output"])
            # `terraform output -json` prints sensitive-marked values in cleartext (the
            # human-readable apply output masks them) — persist only the key names.
            combined_logs = _capped_logs(apply_result.get("logs", ""), "\n[OUTPUT] parsed keys: ",
                                         ", ".join(sorted(outputs.keys())))

            alb_dns = outputs.get("alb_dns", {}).get("value")
            if compute_type == ComputeType.EKS and mock_outputs is None:
                bootstrap = bootstrap_eks_environment(
                    Infrastructure.objects.get(id=infra_id),
                    credentials=credentials,
                    region=region,
                    cluster_name=outputs.get("cluster_name", {}).get("value"),
                )
                alb_dns = bootstrap.alb_dns
                combined_logs = _capped_logs(combined_logs, "\n[BOOTSTRAP]\n", bootstrap.logs)

            with transaction.atomic():
                env = Environment.objects.get(infrastructure_id=infra_id)
                if compute_type == ComputeType.EKS:
                    env.vpc_id = outputs.get("vpc_id", {}).get("value")
                    env.cluster_arn = outputs.get("cluster_arn", {}).get("value")
                    env.ecr_repository_url = outputs.get("ecr_repository_url", {}).get("value")
                    env.alb_dns = alb_dns
                    env.alb_arn = None
                    env.alb_security_group_id = None
                    env.target_group_arn = None
                    env.ecs_task_execution_role_arn = None
                else:
                    env.vpc_id = outputs.get("vpc_id", {}).get("value")
                    env.cluster_arn = outputs.get("cluster_arn", {}).get("value")
                    env.alb_arn = outputs.get("alb_arn", {}).get("value")
                    env.alb_dns = outputs.get("alb_dns", {}).get("value")
                    env.alb_security_group_id = outputs.get("alb_security_group_id", {}).get("value")
                    env.target_group_arn = outputs.get("target_group_arn", {}).get("value")
                    env.ecr_repository_url = outputs.get("ecr_repository_url", {}).get("value")
                    env.ecs_task_execution_role_arn = outputs.get("ecs_task_execution_role_arn", {}).get("value")
                    # Only present in the output list when tf_vars carried enable_https=true
                    # (see _generate_config_ecs) — absent (None) on every plan that hasn't
                    # applied the 443 listener yet, including every pre-F1b-part-2 apply.
                    env.https_listener_arn = outputs.get("https_listener_arn", {}).get("value")
                env.status = "ACTIVE"
                env.error_message = None
                if env.first_activated_at is None:
                    env.first_activated_at = timezone.now()
                env.logs = combined_logs
                env.save()

                infra = Infrastructure.objects.get(id=infra_id)

                # alb_dns (and, once F1b part 2 exists, the cert row) just changed — ask
                # the platform DNS writer to converge. Fires for both real and
                # _mock_provision (mock_outputs is not None), on commit so the writer never
                # reads a half-committed row.
                transaction.on_commit(lambda: request_dns_reconcile(infra_id))

                # TLS bootstrap runs after the DNS reconcile is queued, on the same
                # dispatched job's lock (see run_worker.py's LockHeartbeat) — a bounded
                # ACM poll here is safe under the 60s heartbeat. Idempotent no-op once
                # ISSUED or while a request is already PENDING; never raises, never fails
                # this provision. infra_is_mock/dev_mode are read once here rather than
                # re-derived inside ensure_certificate, mirroring how the real/mock branch
                # was already decided by the caller (provision()/_mock_provision).
                _dev_mode = is_dev_mode(app_config.mode)
                transaction.on_commit(lambda: ensure_certificate(
                    infra, credentials=credentials, region=region,
                    infra_is_mock=infra.is_mock, dev_mode=_dev_mode,
                ))

                databases_payload = TerraformWorker._reconcile_databases(env, outputs)

                from api.messaging.producer.producer import infra_producer
                transaction.on_commit(lambda: infra_producer.publish_infra_created(
                    user_id=infra.user_id,
                    infra_id=infra_id,
                    name=infra.name,
                    cloud_provider=infra.cloud_provider,
                    compute_type=infra.compute_type,
                    max_cpu=infra.max_cpu,
                    max_memory=infra.max_memory,
                    code=infra.code,
                    is_cloud_authenticated=infra.is_cloud_authenticated,
                    is_mock=infra.is_mock,
                    metadata=infra.metadata,
                    dns_label=infra.dns_label,
                    organization_id=infra.organization_id,
                    correlation_id=None
                ))

                # F1b part 3a: dns_label/https_listener_arn (ECS) or eks_ingress_tls_ready
                # (EKS) may all have just changed — refresh application-service's read-model
                # snapshot. Best-effort, never raises (see host_readiness.py).
                transaction.on_commit(lambda: publish_host_readiness(infra_id))

                # Publish environment.updated after a short delay so the application-service
                # has time to process and commit the infrastructure.created event first.
                _env_id = env.id
                import re as _re
                _sg_id = env.alb_security_group_id
                if _sg_id and not _re.match(r'^sg-[0-9a-f]{8,17}$', _sg_id):
                    logger.error(f"Invalid ALB SG ID format '{_sg_id}' for infra {infra_id} — skipping publish")
                    _sg_id = None
                _env_kwargs = {
                    "infra_id": infra_id,
                    "environment_id": _env_id,
                    "status": "ACTIVE",
                    "vpc_id": env.vpc_id,
                    "cluster_arn": env.cluster_arn,
                    "alb_arn": env.alb_arn,
                    "alb_dns": env.alb_dns,
                    "alb_security_group_id": _sg_id,
                    "target_group_arn": env.target_group_arn,
                    "ecr_repository_url": env.ecr_repository_url,
                    "ecs_task_execution_role_arn": env.ecs_task_execution_role_arn,
                    "databases": databases_payload,
                }
                def _publish_env_delayed(**kwargs):
                    time.sleep(3)
                    infra_producer.publish_environment_updated(**kwargs)
                transaction.on_commit(lambda: threading.Thread(
                    target=_publish_env_delayed, kwargs=_env_kwargs, daemon=True
                ).start())
            return True
        else:
            logger.error(
                f"Failed to fetch terraform outputs for {infra_id} after retries: {output_result.get('error')}"
            )
            combined_logs = _capped_logs(apply_result.get("logs", ""), "\n[OUTPUT FETCH FAILED]\n",
                                         output_result.get("error", ""))
            env = Environment.objects.get(infrastructure_id=infra_id)
            if env.first_activated_at is not None:
                # Env was live before this run — a failure to read outputs back must
                # never regress it to ERROR; restore it, don't leave it PROVISIONING. The
                # fixed OUTPUT_FETCH_EXHAUSTED_MESSAGE (not the raw terraform error) is
                # what lands in error_message — the raw diagnostic is already in
                # combined_logs, and this sentence is guaranteed allowlisted (see
                # log_redaction._MARKER) so notifications never see a withheld stub.
                with transaction.atomic():
                    Environment.objects.filter(infrastructure_id=infra_id).update(
                        status="ACTIVE", logs=combined_logs,
                        error_message=_capped_error(OUTPUT_FETCH_EXHAUSTED_MESSAGE),
                    )
                # Any Database row mid-flight in this apply has an unconfirmed outcome —
                # ACTIVE has no reaper coverage, so without a re-enqueue here a row could
                # stay PENDING forever with nothing left to re-drive it. A retried apply
                # against unchanged config is a safe terraform no-op.
                if Database.objects.filter(
                    environment=env, status__in=['PENDING', 'PROVISIONING', 'DELETING']
                ).exists():
                    from api.services.infra_queue import InfraQueue
                    InfraQueue.enqueue_provision(str(infra_id))
                return False
            else:
                # First-time provision: apply succeeded but we could never confirm it.
                # Leaving this in PROVISIONING for the reaper gave no notification either
                # way — treat it exactly like a failed `terraform apply` instead, so it
                # gets the same transient-retry vs. permanent-failure-and-rollback
                # decision _handle_provision_failure already makes, and is never
                # reported as a success.
                TerraformWorker._handle_provision_failure(
                    infra_id,
                    {
                        "error": output_result.get("error", "Unknown error"),
                        "transient": output_result.get("transient", False),
                        "logs": combined_logs,
                    },
                    tf_vars, credentials, region, account_id, retry_count, compute_type,
                )
                return False

    @staticmethod
    def _pre_destroy_cleanup(credentials: dict, region: str, infra, bypass_eks_cap: bool = False) -> str:
        """Pre-clean resources that block Terraform destroy.

        `bypass_eks_cap` is threaded straight through to cleanup_eks_orphans — see its
        docstring. Only ever True for a Nuke infrastructure run.
        """
        if is_dev_mode(app_config.mode):
            logger.warning("MOCK pre-destroy cleanup skipped in dev mode")
            return ""
        infra_id = str(infra.id)

        eks_reap_logs = ""
        if infra.compute_type == ComputeType.EKS:
            try:
                eks_reap_logs = cleanup_eks_orphans(infra, credentials=credentials, bypass_cap=bypass_eks_cap)
            except Exception as e:
                logger.warning(f"EKS pre-destroy reap failed (non-fatal): {e}")
        import boto3
        boto_kwargs = {
            "region_name": region,
            "aws_access_key_id": credentials.get("aws_access_key_id"),
            "aws_secret_access_key": credentials.get("aws_secret_access_key"),
            "aws_session_token": credentials.get("aws_session_token"),
        }
        account_id = credentials.get("account_id", "")

        # 1. Force-unlock any stale Terraform state lock in DynamoDB
        try:
            table = f"launchpad-tf-locks-{account_id}-{region}"
            lock_key = f"launchpad-tf-state-{account_id}-{region}/infra/{infra_id}/terraform.tfstate"
            dynamodb = boto3.client("dynamodb", **boto_kwargs)
            dynamodb.delete_item(
                TableName=table,
                Key={"LockID": {"S": lock_key}}
            )
            logger.info(f"Force-unlocked Terraform state lock for {infra_id}")
        except Exception as e:
            logger.warning(f"State lock cleanup (non-fatal): {e}")

        # 2. Delete any lingering ENIs in the VPC tagged to this infra (unblocks SG deletion)
        try:
            ec2 = boto3.client("ec2", **boto_kwargs)
            enis = ec2.describe_network_interfaces(
                Filters=[{"Name": "tag:InfraID", "Values": [str(infra_id)]}]
            )["NetworkInterfaces"]
            for eni in enis:
                eni_id = eni["NetworkInterfaceId"]
                attachment = eni.get("Attachment", {})
                if attachment.get("AttachmentId") and attachment.get("Status") != "detached":
                    try:
                        ec2.detach_network_interface(AttachmentId=attachment["AttachmentId"], Force=True)
                        time.sleep(2)
                    except Exception:  # noqa: S110 - best-effort detach, the delete below is the real signal
                        pass
                try:
                    ec2.delete_network_interface(NetworkInterfaceId=eni_id)
                    logger.info(f"Deleted ENI {eni_id}")
                except Exception as e:
                    logger.warning(f"Could not delete ENI {eni_id}: {e}")
        except Exception as e:
            logger.warning(f"ENI pre-clean failed (non-fatal): {e}")

        # 3. Remove inbound rules in OTHER security groups that reference our SGs as source.
        try:
            ec2 = boto3.client("ec2", **boto_kwargs)
            our_sgs = ec2.describe_security_groups(
                Filters=[{"Name": "tag:InfraID", "Values": [str(infra_id)]}]
            )["SecurityGroups"]
            our_sg_ids = {sg["GroupId"] for sg in our_sgs}

            for sg_id in our_sg_ids:
                referencing = ec2.describe_security_groups(
                    Filters=[{"Name": "ip-permission.group-id", "Values": [sg_id]}]
                )["SecurityGroups"]
                for ref_sg in referencing:
                    if ref_sg["GroupId"] in our_sg_ids:
                        continue
                    rules_to_revoke = [
                        perm for perm in ref_sg.get("IpPermissions", [])
                        if any(pair.get("GroupId") == sg_id for pair in perm.get("UserIdGroupPairs", []))
                    ]
                    if rules_to_revoke:
                        ec2.revoke_security_group_ingress(
                            GroupId=ref_sg["GroupId"],
                            IpPermissions=rules_to_revoke,
                        )
                        logger.info(f"Revoked {len(rules_to_revoke)} inbound rule(s) in {ref_sg['GroupId']} referencing {sg_id}")
        except Exception as e:
            logger.warning(f"Cross-SG rule cleanup failed (non-fatal): {e}")

        # 4. Delete the app security group. Both services create it with boto3, outside
        # terraform state, and AWS refuses to delete a VPC that still holds it, so without
        # this the VPC destroy retries on DependencyViolation until terraform times out.
        try:
            TerraformWorker._delete_app_security_group(boto3.client("ec2", **boto_kwargs), infra)
        except Exception as e:
            logger.warning(f"App security group delete failed (non-fatal): {e}")

        return eks_reap_logs

    @staticmethod
    def _delete_app_security_group(ec2, infra) -> None:
        """Every rule naming it as source goes first, our own database SGs' included: a
        nuke destroys those databases in this same terraform run, after this step."""
        app_sg_id = TerraformWorker._find_app_security_group(ec2, infra)
        if not app_sg_id:
            return
        referencing = ec2.describe_security_groups(
            Filters=[{"Name": "ip-permission.group-id", "Values": [app_sg_id]}]
        )["SecurityGroups"]
        for ref_sg in referencing:
            if ref_sg["GroupId"] == app_sg_id:
                continue
            rules = [
                perm for perm in ref_sg.get("IpPermissions", [])
                if any(pair.get("GroupId") == app_sg_id for pair in perm.get("UserIdGroupPairs", []))
            ]
            if rules:
                ec2.revoke_security_group_ingress(GroupId=ref_sg["GroupId"], IpPermissions=rules)
                logger.info(f"Revoked {len(rules)} inbound rule(s) in {ref_sg['GroupId']} referencing {app_sg_id}")
        ec2.delete_security_group(GroupId=app_sg_id)
        logger.info(f"Deleted app security group {app_sg_id}")

    @staticmethod
    def _find_app_security_group(ec2, infra) -> str | None:
        """Only inside this infra's own VPC: the name alone is a customer-writable string."""
        vpc_id = (
            Environment.objects.filter(infrastructure_id=infra.id)
            .exclude(vpc_id__isnull=True).exclude(vpc_id="")
            .values_list("vpc_id", flat=True).first()
        )
        if not vpc_id:
            return None
        found = ec2.describe_security_groups(Filters=[
            {"Name": "vpc-id", "Values": [vpc_id]},
            {"Name": "group-name", "Values": [app_security_group_name(str(infra.id))]},
        ])["SecurityGroups"]
        return found[0]["GroupId"] if found else None

    @staticmethod
    def destroy(infra_id: str, nuke: bool = False):
        """Destroy infrastructure.

        `nuke` is set only by NukeWorker, after its own apps/databases steps have
        already run. It changes three things: (1) skips the live-database refusal below
        — a nuke run tears databases down as part of this same terraform destroy, not
        beforehand, so a live row here is expected, not a bug; (2) passes
        skip_final_snapshot=true into the generated database module blocks, per the
        Nuke infrastructure product decision (no final snapshot — NukeWorker's own
        databases step separately deletes any pre-existing one); (3) lifts the
        EKS-orphan-reap safety cap (see cleanup_eks_orphans) since a nuke intends to
        remove everything this cluster owns.
        """
        try:
            # Defense-in-depth: the primary guard lives at the service layer
            # (delete_infrastructure, before this job is ever enqueued). Re-checked here
            # so this method is safe even if invoked some other way — must run before the
            # DESTROYING status update and before any AWS-touching cleanup. Nuke is the
            # one caller that intentionally destroys with live database rows still
            # present — it deletes them as part of this same terraform destroy.
            live_dbs = Database.objects.filter(
                environment__infrastructure_id=infra_id
            ).exclude(status='DELETED')
            if live_dbs.exists() and not nuke:
                logger.error(
                    f"Refusing to destroy infra {infra_id}: {live_dbs.count()} live database row(s)"
                )
                with transaction.atomic():
                    Environment.objects.filter(infrastructure_id=infra_id).update(
                        status="ERROR",
                        error_message=_capped_error(
                            f"Destroy blocked: {live_dbs.count()} database(s) must be deleted first"
                        ),
                    )
                return

            with transaction.atomic():
                Environment.objects.filter(infrastructure_id=infra_id).update(status="DESTROYING")
            
            try:
                infra = Infrastructure.objects.get(id=infra_id)
                metadata = infra.metadata or {}
            except Infrastructure.DoesNotExist:
                logger.warning(f"Infrastructure {infra_id} already deleted, skipping destroy")
                # Belt-and-braces for a pre-existing ledger row from before this guard
                # existed — desired state resolves to empty with no Infrastructure row to
                # read, so this is a plain best-effort cleanup request, not a blocking wait.
                try:
                    request_dns_reconcile(infra_id, coalesce=False)
                except Exception:
                    logger.warning(f"platform DNS reconcile request failed for {infra_id} (non-fatal)", exc_info=True)
                with transaction.atomic():
                    Environment.objects.filter(infrastructure_id=infra_id).update(
                        status="DESTROYED", **EKS_TLS_TEARDOWN_FIELDS,
                    )
                return

            # Mock/real gate BEFORE the teardown call below, not after: mark_dns_teardown_
            # requested() is monotonic and irreversible, so a mismatched infra (a mock
            # destroyed outside dev mode, or vice versa) must be refused before it can set
            # that marker — refusing afterward would leave the marker set on an infra whose
            # destroy never actually happened.
            dev_mode = is_dev_mode(app_config.mode)
            if infra.is_mock and not dev_mode:
                raise ValueError("Refusing to destroy a mock infrastructure outside dev mode")
            if dev_mode and not infra.is_mock:
                raise ValueError("Refusing mock destroy against a real infrastructure")

            # Writer-side deletes (wildcard -> edge) need no customer credentials, so they
            # run before _pre_destroy_cleanup and before the AssumeRole call below — they
            # must succeed even if the customer has already deleted the deployment role.
            # This call raises (propagating to the outer except, which only logs — see
            # below) if the writer does not confirm teardown within its timeout, leaving
            # Environment.status at DESTROYING (set above) for the reaper to re-enqueue,
            # per the F1b security pre-review.
            request_and_await_dns_teardown(infra_id)

            # F1b part 3b: every custom domain on this infra must have its ALB rules, SNI
            # certificate, and ACM certificate gone before the ALB itself is destroyed
            # (real) or the infra is marked DESTROYED (mock) — an ACM certificate survives
            # ALB deletion, so leaving this any later would orphan it in the customer's
            # account forever. Runs for both mock and real (the gate above already
            # confirmed infra.is_mock == dev_mode). teardown_for_infrastructure already
            # catches a single domain's failure internally; the try/except here is a
            # second line of defense so nothing about custom domains can ever block a
            # destroy or the DNS teardown above (H2).
            try:
                from api.services.custom_domain_service import CustomDomainService
                CustomDomainService().teardown_for_infrastructure(infra)
            except Exception:
                logger.warning("custom-domain teardown failed for infra %s (non-fatal)", infra_id, exc_info=True)

            if infra.is_mock:
                logger.warning(
                    "MOCK destroy in dev mode (no terraform, no AWS)",
                    extra={"infra_id": str(infra_id), "is_mock": True},
                )
                with transaction.atomic():
                    Environment.objects.filter(infrastructure_id=infra_id).update(
                        status="DESTROYED", logs="[MOCK] destroyed", **EKS_TLS_TEARDOWN_FIELDS,
                    )
                return

            region = metadata.get("aws_region", "us-west-2")
            account_id = infra.code or "default"

            # Credentials are no longer persisted, so there is no stored fallback to degrade to.
            # Continuing with empty creds would skip the EKS orphan reap and then fail inside
            # terraform anyway; raising leaves the env DESTROYING for the reaper to retry.
            try:
                credentials = authenticate_infrastructure(infra)
                infra.refresh_from_db()
                metadata = infra.metadata or {}
                logger.info(f"Re-authenticated infrastructure {infra_id} for destroy")
            except Exception as e:
                raise RuntimeError(
                    f"Cannot destroy {infra_id}: AssumeRole failed ({type(e).__name__})"
                ) from e

            credentials["account_id"] = account_id

            pre_destroy_logs = TerraformWorker._pre_destroy_cleanup(credentials, region, infra, bypass_eks_cap=nuke)

            tf_vars = {
                "environment": f"cli-{infra_id}",
                "owner": str(infra.user_id),
                "project": "launchpad-infra",
                "aws_region": region,
                "vpc_cidr": metadata.get("vpc_cidr", "10.0.0.0/16"),
                "cluster_version": metadata.get("cluster_version", DEFAULT_EKS_CLUSTER_VERSION),
                "skip_final_snapshot": nuke,
            }

            result = TerraformWorker._exec_tf(
                ["terraform", "destroy", "-auto-approve", "-no-color", "-input=false"],
                tf_vars, credentials, str(infra_id), region, account_id, infra.compute_type,
                ensure_backend=False  # bucket already exists from provision
            )

            # Best-effort regardless of the destroy outcome, with its own internal
            # ResourceInUse retry/backoff (see the hook) — a listener terraform failed to
            # remove is not automatically retried by anything else: a failed destroy parks
            # the environment in ERROR, which the periodic reaper does not re-drive (it
            # only re-enqueues PROVISIONING/UPDATING/DESTROYING), so this call's own retry
            # loop is the only chance this certificate gets deleted before the row is
            # cascade-deleted along with Infrastructure. A final failure is logged at ERROR
            # with the ARN — see delete_acm_certificate_after_listener_removed. The
            # validation CNAME's removal already happened above via
            # request_and_await_dns_teardown and does not depend on this call at all.
            delete_acm_certificate_after_listener_removed(
                infra_id, credentials=credentials, region=region,
                infra_is_mock=infra.is_mock, dev_mode=dev_mode,
            )

            destroy_logs = (pre_destroy_logs + "\n" if pre_destroy_logs else "") + result.get("logs", "")
            with transaction.atomic():
                if result["success"]:
                    Environment.objects.filter(infrastructure_id=infra_id).update(
                        status="DESTROYED", logs=_capped_logs(destroy_logs), **EKS_TLS_TEARDOWN_FIELDS,
                    )
                    logger.info(f"Infrastructure {infra_id} destroyed")
                else:
                    Environment.objects.filter(infrastructure_id=infra_id).update(
                        status="ERROR",
                        error_message=_capped_error(f"Destroy failed: {result.get('error')}"),
                        logs=_capped_logs(destroy_logs)
                    )
                    logger.error(f"Destroy failed for {infra_id}: {result.get('error')}")
        
        except Exception as e:
            logger.error(f"Destroy failed for {infra_id}: {redact_provisioning_text(str(e)).text}",
                         exc_info=False)
