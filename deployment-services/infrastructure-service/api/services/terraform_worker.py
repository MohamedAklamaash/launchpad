import fcntl
import json
import logging
import os
import subprocess
import threading
import time
from pathlib import Path

import boto3
from api.cloud_providers.aws.authenticate import authenticate_infrastructure
from api.cloud_providers.registry import adapter_for
from api.cloud_providers.terraform_layout import BUILD_OUTPUT_KEYS
from api.common.envs.application import app_config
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
from api.services.terraform_config import (
    _LIVE_DB_STATUSES_FOR_CONFIG,
    DEFAULT_EKS_CLUSTER_VERSION,
    EKS_SUPPORTED_CLUSTER_VERSIONS,
    TerraformConfigMixin,
)
from api.services.terraform_support import _CREDENTIAL_KEYS, TerraformSupportMixin
from botocore.exceptions import ClientError
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from shared.aws.app_security_group import (
    app_security_group_name,
)
from shared.aws.cost_tags import TAG_MANAGED_KEY
from shared.enums.orchestrator import ComputeType
from shared.mode import DEMO_INFRASTRUCTURE_MESSAGE, is_dev_mode

logger = logging.getLogger(__name__)

__all__ = (
    "DEFAULT_EKS_CLUSTER_VERSION",
    "EKS_SUPPORTED_CLUSTER_VERSIONS",
    "MAX_ERROR_CHARS",
    "MAX_LOG_CHARS",
    "MAX_RETRIES",
    "OUTPUT_FETCH_EXHAUSTED_MESSAGE",
    "TF_MODULES_DIR",
    "TRANSIENT_RETRIES_EXHAUSTED_MESSAGE",
    "TerraformWorker",
    "_capped_error",
    "_capped_logs",
)

TF_MODULES_DIR = Path(__file__).resolve().parent.parent.parent / "infra" / "aws"
MAX_RETRIES = 3
MOCK_PROVISION_DELAY_SECONDS = 4
MAX_LOG_CHARS = 256_000
MAX_ERROR_CHARS = 8_000

OUTPUT_FETCH_RETRY_DELAYS_SECONDS = (5, 10, 20)

ENDPOINT_OVERRIDE_TF = 'provider "aws" {\n  s3_use_path_style = true\n}\n'

OUTPUT_FETCH_EXHAUSTED_MESSAGE = "could not read terraform outputs; reprovision to retry"

TRANSIENT_RETRIES_EXHAUSTED_MESSAGE = (
    f"Provisioning failed after {MAX_RETRIES + 1} attempts due to a temporary AWS or "
    "Terraform error. Reprovision to try again."
)

EKS_TLS_TEARDOWN_FIELDS = {
    "eks_ingress_tls_ready": False,
    "eks_ingress_tls_cert_arn": None,
    "eks_ingress_tls_patch_attempted_at": None,
}


def _capped_logs(*parts) -> str:
    return clip_tail(redact_provisioning_text("".join(part or "" for part in parts)).text, MAX_LOG_CHARS)


def _capped_error(*parts) -> str:
    pieces = [clip_head(redact_provisioning_text(part).text, MAX_ERROR_CHARS) for part in parts if part]
    return "\n".join(piece for piece in pieces if piece)


def _output_log_names(infra_id, outputs) -> list:
    provider = Infrastructure.objects.filter(id=infra_id).values_list("cloud_provider", flat=True).first()
    adapter = adapter_for(provider) or adapter_for("aws")
    return adapter.output_log_names({key: (entry or {}).get("value") for key, entry in outputs.items()})


class TerraformWorker(
    TerraformSupportMixin,
    TerraformConfigMixin,
):
    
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
                    # Shared by every infrastructure in this account+region: managed, not one infra's.
                    s3.put_bucket_tagging(Bucket=bucket, Tagging={"TagSet": [{"Key": TAG_MANAGED_KEY, "Value": "true"}]})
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
                    BillingMode="PAY_PER_REQUEST",
                    Tags=[{"Key": TAG_MANAGED_KEY, "Value": "true"}],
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
    def _exec_tf(cmd: list, env_vars: dict, credentials: dict, infra_id: str, region: str, account_id: str,
                 compute_type: str = ComputeType.ECS_FARGATE, ensure_backend: bool = True) -> dict:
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
                "TF_PLUGIN_CACHE_MAY_BREAK_DEPENDENCY_LOCK_FILE": "true",
            })
            init_cmd = ["terraform", "init", "-no-color", "-input=false"]
            if endpoint_url:
                env["AWS_ENDPOINT_URL"] = endpoint_url
                init_cmd.append("-backend-config=use_path_style=true")
            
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
        adapter = adapter_for(infra.cloud_provider)
        region = adapter.demo_region(infra)
        outputs = adapter.demo_environment_outputs(infra, region, infra.compute_type)
        live_dbs = list(Database.objects.filter(
            environment_id=env.id, status__in=_LIVE_DB_STATUSES_FOR_CONFIG
        ))
        account_id = infra.code or "mock"
        for db in live_dbs:
            outputs.update(adapter.demo_database_outputs(db, region=region, account_id=account_id))
        stages = adapter.demo_provision_stages(infra, region, outputs, live_dbs)
        TerraformWorker._play_mock_stages(env.id, stages)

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
            {"logs": "\n".join(stages) if stages else "[MOCK] synthesized environment outputs", "outputs": outputs},
            tf_vars={}, credentials={}, region=region, account_id=infra.code or "mock",
            compute_type=infra.compute_type,
            mock_outputs=outputs,
        )
        logger.info(f"MOCK infrastructure {infra_id} provisioned successfully")

    @staticmethod
    def _play_mock_stages(env_id, stages) -> None:
        if not stages:
            time.sleep(MOCK_PROVISION_DELAY_SECONDS)
            return
        pause = MOCK_PROVISION_DELAY_SECONDS / len(stages)
        for done in range(1, len(stages) + 1):
            Environment.objects.filter(id=env_id).update(logs="\n".join(stages[:done]))
            time.sleep(pause)

    @staticmethod
    def _forget_demo_infrastructure(infra_id: str) -> None:
        from api.models.platform_dns_record import PlatformDnsRecord

        logger.warning(
            "Removing demo infrastructure %s outside dev mode: it never existed in AWS, so "
            "only its database rows (and its in-memory DNS ledger) are deleted",
            infra_id,
        )
        with transaction.atomic():
            PlatformDnsRecord.objects.filter(infrastructure_id=infra_id).delete()
            Environment.objects.filter(infrastructure_id=infra_id).update(
                status="DESTROYED",
                logs="Demo infrastructure removed. It never existed in AWS, so nothing was destroyed there.",
                **EKS_TLS_TEARDOWN_FIELDS,
            )

    @staticmethod
    def provision(infra_id: str, retry_count: int = 0):
        dev_mode = is_dev_mode(app_config.mode)
        try:
            infra = Infrastructure.objects.get(id=infra_id)
            if infra.is_mock and not dev_mode:
                raise ValueError(DEMO_INFRASTRUCTURE_MESSAGE)
            if dev_mode and not infra.is_mock:
                raise ValueError("Refusing mock provisioning against a real infrastructure")
            if not infra.is_mock and not adapter_for(infra.cloud_provider).provisions_for_real(infra.compute_type):
                raise ValueError(
                    f"Refusing to provision {infra.cloud_provider} {infra.compute_type} infrastructure: no real provisioner"
                )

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
                adapter_for(infra.cloud_provider).demo_authenticate(infra)
                infra.refresh_from_db()
                TerraformWorker._mock_provision(infra_id, infra)
                return

            provisioner = adapter_for(infra.cloud_provider).provisioner_for(infra.compute_type)
            if provisioner is not None:
                provisioner.provision(infra, retry_count)
                return

            with transaction.atomic():
                env = Environment.objects.select_for_update().get(infrastructure_id=infra_id)
                is_update = env.first_activated_at is not None
                env.status = "UPDATING" if is_update else "PROVISIONING"
                env.retry_count = retry_count
                env.save(update_fields=['status', 'retry_count'])

            credentials = authenticate_infrastructure(infra)
            infra.refresh_from_db()

            metadata = infra.metadata or {}
            if metadata.get("aws_region") is not None:
                validate_aws_region(metadata["aws_region"])
            if metadata.get("vpc_cidr") is not None:
                validate_vpc_cidr(metadata["vpc_cidr"])
            region = metadata.get("aws_region", "us-west-2")
            account_id = infra.code or "default"
            compute_type = infra.compute_type

            db_app_sg_id = ""
            live_db_count = Database.objects.filter(
                environment_id=env.id, status__in=_LIVE_DB_STATUSES_FOR_CONFIG
            ).count()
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
                "in_account_build": adapter_for(infra.cloud_provider).builds_in_account(infra),
            }

            if compute_type == ComputeType.ECS_FARGATE:
                issued_cert = InfrastructureCertificate.objects.filter(
                    infrastructure_id=infra_id, tls_status=InfrastructureCertificate.TLS_ISSUED,
                ).first()
                if issued_cert is not None and issued_cert.cert_arn:
                    tf_vars["enable_https"] = True
                    tf_vars["certificate_arn"] = issued_cert.cert_arn

            adapter = adapter_for(infra.cloud_provider)
            if adapter.app_cdn_enabled(infra):
                tf_vars["enable_cdn"] = True
                # Legacy platform hostnames reach the ALB directly, so it stays public for them.
                tf_vars["alb_public_ingress"] = adapter.uses_platform_edge_for(compute_type)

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
        error = result.get("error", "Unknown error")
        logs = result.get("logs", "")
        
        logger.error(f"Terraform apply failed for {infra_id}: {error}")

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

        env = Environment.objects.get(infrastructure_id=infra_id)
        if env.first_activated_at is not None:
            logger.error(f"Provision failed for previously-activated {infra_id}; keeping ACTIVE, skipping destroy")
            with transaction.atomic():
                Environment.objects.filter(infrastructure_id=infra_id).update(
                    status="ACTIVE",
                    logs=_capped_logs(env.logs, "\n[FAILED UPDATE]\n", logs),
                    error_message=_capped_error(f"Update failed; environment restored to ACTIVE: {error}"),
                )
                Database.objects.filter(
                    environment=env, status__in=['PENDING', 'PROVISIONING', 'DELETING']
                ).update(status='ERROR', error_message=_capped_error(f"Update failed: {error}"))
            return

        logger.error(f"Permanent failure, triggering destroy for {infra_id}")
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
        error_message = (
            _capped_error(TRANSIENT_RETRIES_EXHAUSTED_MESSAGE) if result["transient"]
            else _capped_error(error, f"Cleanup: {cleanup_status}")
        )
        with transaction.atomic():
            Environment.objects.filter(infrastructure_id=infra_id).update(
                status="ERROR", logs=combined_logs, error_message=error_message,
            )
    

    @staticmethod
    def _fetch_outputs_with_retry(tf_vars, credentials, infra_id, region, account_id, compute_type):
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
                      compute_type=ComputeType.ECS_FARGATE, mock_outputs=None, retry_count=0,
                      prefetched_outputs=None) -> bool:
        if mock_outputs is not None:
            output_result = {
                "success": True,
                "output": json.dumps({k: {"value": v} for k, v in mock_outputs.items()}),
                "logs": "[MOCK OUTPUT] synthesized",
            }
        elif prefetched_outputs is not None:
            output_result = {
                "success": True,
                "output": json.dumps({k: {"value": v} for k, v in prefetched_outputs.items()}),
                "logs": "[OUTPUT] read after apply",
            }
        else:
            output_result = TerraformWorker._fetch_outputs_with_retry(
                tf_vars, credentials, infra_id, region, account_id, compute_type
            )

        if output_result["success"]:
            outputs = json.loads(output_result["output"])
            combined_logs = _capped_logs(apply_result.get("logs", ""), "\n[OUTPUT] parsed keys: ",
                                         ", ".join(_output_log_names(infra_id, outputs)))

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
                    env.https_listener_arn = outputs.get("https_listener_arn", {}).get("value")
                    env.app_domain = outputs.get("app_domain", {}).get("value")
                    env.cdn_distribution_id = outputs.get("cdn_distribution_id", {}).get("value")
                    env.origin_verify_secret = outputs.get("origin_verify_header", {}).get("value")
                for key in BUILD_OUTPUT_KEYS:
                    setattr(env, key, outputs.get(key, {}).get("value"))
                env.status = "ACTIVE"
                env.error_message = None
                if env.first_activated_at is None:
                    env.first_activated_at = timezone.now()
                env.logs = combined_logs
                env.save()

                infra = Infrastructure.objects.get(id=infra_id)

                if adapter_for(infra.cloud_provider).uses_platform_edge_for(infra.compute_type):
                    transaction.on_commit(lambda: request_dns_reconcile(infra_id))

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
                    organization_id=infra.organization_id, region=infra.region, provider_identity=infra.provider_identity,
                    correlation_id=None
                ))

                transaction.on_commit(lambda: publish_host_readiness(infra_id))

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
                    **{key: getattr(env, key) for key in BUILD_OUTPUT_KEYS},
                    "app_domain": env.app_domain,
                    "origin_verify_secret": env.origin_verify_secret,
                    "databases": databases_payload,
                }
                def _publish_env_delayed(**kwargs):
                    # Event.wait, not time.sleep: a test that patches time.sleep must not see this wait.
                    threading.Event().wait(3)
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
                with transaction.atomic():
                    Environment.objects.filter(infrastructure_id=infra_id).update(
                        status="ACTIVE", logs=combined_logs,
                        error_message=_capped_error(OUTPUT_FETCH_EXHAUSTED_MESSAGE),
                    )
                if Database.objects.filter(
                    environment=env, status__in=['PENDING', 'PROVISIONING', 'DELETING']
                ).exists():
                    from api.services.infra_queue import InfraQueue
                    InfraQueue.enqueue_provision(str(infra_id))
                return False
            else:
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

        try:
            TerraformWorker._delete_app_security_group(boto3.client("ec2", **boto_kwargs), infra)
        except Exception as e:
            logger.warning(f"App security group delete failed (non-fatal): {e}")

        return eks_reap_logs

    @staticmethod
    def _delete_app_security_group(ec2, infra) -> None:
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
    def destroy(infra_id: str, nuke: bool = False, retain_snapshots: bool = False):
        try:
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
                try:
                    request_dns_reconcile(infra_id, coalesce=False)
                except Exception:
                    logger.warning(f"platform DNS reconcile request failed for {infra_id} (non-fatal)", exc_info=True)
                with transaction.atomic():
                    Environment.objects.filter(infrastructure_id=infra_id).update(
                        status="DESTROYED", **EKS_TLS_TEARDOWN_FIELDS,
                    )
                return

            dev_mode = is_dev_mode(app_config.mode)
            if infra.is_mock and not dev_mode:
                TerraformWorker._forget_demo_infrastructure(infra_id)
                return
            if dev_mode and not infra.is_mock:
                raise ValueError("Refusing mock destroy against a real infrastructure")

            if adapter_for(infra.cloud_provider).uses_platform_edge_for(infra.compute_type):
                request_and_await_dns_teardown(infra_id)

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

            provisioner = adapter_for(infra.cloud_provider).provisioner_for(infra.compute_type)
            if provisioner is not None:
                provisioner.destroy(infra)
                return

            region = metadata.get("aws_region", "us-west-2")
            account_id = infra.code or "default"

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
                "skip_final_snapshot": nuke and not retain_snapshots,
                "in_account_build": adapter_for(infra.cloud_provider).builds_in_account(infra),
            }

            result = TerraformWorker._exec_tf(
                ["terraform", "destroy", "-auto-approve", "-no-color", "-input=false"],
                tf_vars, credentials, str(infra_id), region, account_id, infra.compute_type,
                ensure_backend=False
            )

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
