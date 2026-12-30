import logging
import uuid

from api.models.environment import Environment
from api.repositories.infrastructure import InfrastructureRepository
from api.services.log_redaction import redact_provisioning_text
from api.services.org_authz import Capability, get_infra_with_capability, orgs_enabled
from api.services.terraform_worker import MAX_LOG_CHARS
from shared.errors.failure_hints import explain_failure_or_generic

logger = logging.getLogger(__name__)

_CLIP_SLACK = 4096


class ProvisioningLogsService:
    def __init__(self):
        self.infra_repo = InfrastructureRepository()

    def get_logs(self, user_id, infra_id, actor=None):
        env = self._get_owned_environment(user_id, infra_id, actor)
        truncated = len(env.logs or "") >= MAX_LOG_CHARS - _CLIP_SLACK
        logs = _reread(infra_id, "logs", env.logs)
        error = _reread(infra_id, "error_message", env.error_message)
        return {
            "status": env.status,
            "error_message": error.text or None,
            "failure_hint": explain_failure_or_generic(
                error.text, env.infrastructure.cloud_provider, "provision", deployment_id=str(infra_id),
            ),
            "logs": logs.text,
            "withheld_lines": logs.withheld_lines,
            "truncated": truncated,
            "updated_at": env.updated_at,
        }

    def _get_owned_environment(self, user_id, infra_id, actor=None):
        if orgs_enabled():
            infra = get_infra_with_capability(actor, infra_id, Capability.MANAGE_INFRASTRUCTURE)
        else:
            try:
                uuid.UUID(str(infra_id))
            except ValueError:
                raise LookupError("Infrastructure not found")
            infra = self.infra_repo.get_by_id(user_id, infra_id)
            if not infra:
                raise LookupError("Infrastructure not found")
            if str(infra.user_id) != str(user_id):
                raise PermissionError("Only the infrastructure owner can view provisioning logs")
        try:
            return Environment.objects.get(infrastructure_id=infra.id)
        except Environment.DoesNotExist:
            raise LookupError("Environment not found")


def _reread(infra_id, field, stored):
    result = redact_provisioning_text(stored)
    if result.text != (stored or ""):
        logger.warning(f"Stored {field} for infra {infra_id} was not redacted at write time; serving re-redacted value")
    return result
