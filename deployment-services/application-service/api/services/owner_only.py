import uuid

from shared.enums.orchestrator import ComputeType
from shared.enums.user_role import UserRole

from api.models.application import Application
from api.models.environment import Environment
from api.services.infrastructure_permissions import InfrastructurePermissions
from api.services.org_authz import Capability, get_app_with_capability, orgs_enabled


class NotDeployedError(Exception):
    pass


def get_owner_authorized_app(user_id, app_id, actor=None) -> Application:
    if orgs_enabled():
        return get_app_with_capability(actor, app_id, Capability.LOGS_METRICS)
    try:
        uuid.UUID(str(app_id))
    except ValueError:
        raise LookupError("Application not found") from None
    try:
        app = Application.objects.select_related("infrastructure").get(id=app_id)
    except Application.DoesNotExist:
        raise LookupError("Application not found") from None
    role = InfrastructurePermissions.get_user_role(app.infrastructure, user_id)
    if role is None:
        raise LookupError("Application not found")
    if role != UserRole.SUPER_ADMIN:
        raise PermissionError("Only the infrastructure owner can perform this action")
    return app


def get_deployed_environment(app: Application, infra) -> Environment:
    env = Environment.objects.filter(infrastructure_id=infra.id).first()
    if not env or env.status != "ACTIVE" or not env.cluster_arn:
        raise NotDeployedError("Environment is not active")
    is_eks = infra.compute_type == ComputeType.EKS
    deployed = (app.runtime_refs or {}).get("namespace") if is_eks else app.service_arn or (
        app.kind == "cron" and app.task_definition_arn
    )
    if not deployed:
        raise NotDeployedError("Application has not been deployed")
    return env
