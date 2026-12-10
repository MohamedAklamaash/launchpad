import os
from pathlib import Path

import boto3
from api.common import naming
from api.models.database import Database
from api.models.environment import Environment
from api.services.log_redaction import redact_provisioning_text
from shared.aws.app_security_group import get_or_create_app_security_group

_CREDENTIAL_KEYS = ("aws_access_key_id", "aws_secret_access_key", "aws_session_token")


class TerraformSupportMixin:
    @staticmethod
    def _generate_unique_suffix(infra_id: str) -> str:
        return naming.unique_suffix(infra_id)

    @staticmethod
    def _plugin_cache_dir() -> Path:
        cache = Path(os.environ.get(
            "LAUNCHPAD_TF_PLUGIN_CACHE_DIR",
            Path.home() / ".cache" / "launchpad" / "tf-plugin-cache",
        ))
        cache.mkdir(parents=True, exist_ok=True, mode=0o700)
        cache.chmod(0o700)
        return cache

    @staticmethod
    def _tf_result(success: bool, logs: list, credentials: dict, *,
                   error: str | None = None, output: str | None = None) -> dict:
        secrets = [credentials.get(k, "") for k in _CREDENTIAL_KEYS]
        result = {
            "success": success,
            "transient": TerraformSupportMixin._is_transient_error(error or ""),
            "logs": redact_provisioning_text("\n".join(logs), secrets=secrets).text,
        }
        if error is not None:
            result["error"] = redact_provisioning_text(error, secrets=secrets).text
        if output is not None:
            result["output"] = output
        return result

    @staticmethod
    def _is_transient_error(error: str) -> bool:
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
            "state lock",
            "conditionalcheckfailedexception",
            "provisionedthroughputexceededexception",
            "requesterror: send request failed",
        ]
        return any(pattern.lower() in error.lower() for pattern in transient_patterns)

    @staticmethod
    def _ensure_app_security_group(credentials: dict, region: str, vpc_id: str, infra_id: str) -> str:
        ec2 = boto3.client(
            "ec2", region_name=region,
            aws_access_key_id=credentials.get("aws_access_key_id"),
            aws_secret_access_key=credentials.get("aws_secret_access_key"),
            aws_session_token=credentials.get("aws_session_token"),
        )
        return get_or_create_app_security_group(ec2, infra_id, vpc_id)

    @staticmethod
    def _reconcile_databases(env: Environment, outputs: dict) -> list:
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
                db.status = 'ERROR'
                db.error_message = 'Apply succeeded but produced no output for this database'
                db.save(update_fields=['status', 'error_message', 'updated_at'])

            payload.append({
                'id': str(db.id), 'name': db.name, 'engine': db.engine,
                'host': db.host, 'port': db.port, 'secret_arn': db.secret_arn,
                'status': db.status,
            })
        return payload
