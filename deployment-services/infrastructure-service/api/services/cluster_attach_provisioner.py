"""Provisioning for a cluster the customer already runs: there is nothing to create.

"Provision" connects with the sealed ServiceAccount token, checks that the Role still covers
every call a deploy makes, and records the cluster as the environment. "Destroy" forgets the
token; what is in the customer's namespace stays theirs (the onboarding script's --help and
docs/ONBOARDING_KUBERNETES.md say how to remove it).
"""
import logging

from api.cloud_providers.adapters.base import ProvisioningUnavailable
from api.models.environment import Environment
from api.models.infrastructure import Infrastructure
from api.services import provisioning_messages as msg
from api.services.layout_provisioner import LayoutProvisioner
from django.db import transaction

logger = logging.getLogger(__name__)


class ClusterAttachProvisioner(LayoutProvisioner):
    def provision(self, infra, retry_count: int = 0) -> None:
        if not self.adapter.provisions_for_real(infra.compute_type):
            self._refuse(infra)
            return
        env = self._mark(infra, retry_count)
        namespace = (infra.provider_identity or {}).get("namespace") or ""
        from api.cloud_providers.byo import agent

        if agent.is_agent_mode(infra):
            Environment.objects.filter(id=env.id).update(logs=msg.BYO_AGENT_WAITING)
            if not agent.wait_for_agent(infra):
                self._fail(env, msg.BYO_AGENT_CONNECTED_LATE, msg.BYO_AGENT_WAITING)
                return
        try:
            version, missing = self.adapter.probe_cluster(infra)
        except (ProvisioningUnavailable, ValueError) as e:
            self._fail(env, str(e), "")
            return
        if missing:
            self._fail(env, msg.byo_missing_grants(namespace, missing), "")
            return

        from api.services.terraform_worker import TerraformWorker

        TerraformWorker._save_outputs(
            str(infra.id), {"logs": msg.byo_connected(version, namespace)}, tf_vars={}, credentials={},
            region=infra.region, account_id=infra.code, compute_type=infra.compute_type,
            prefetched_outputs=self.adapter.attached_environment_outputs(infra),
        )

    def destroy(self, infra) -> None:
        from api.cloud_providers.byo import agent

        with transaction.atomic():
            agent.forget(infra)
            Infrastructure.objects.filter(id=infra.id).update(provider_credential=None)
            Environment.objects.filter(infrastructure_id=infra.id).update(
                status="DESTROYED", logs=msg.BYO_FORGOTTEN, error_message=None,
            )
        logger.info("Forgot the sealed ServiceAccount token of cluster infrastructure %s", infra.id)

    def _refuse(self, infra) -> None:
        logger.error("Refusing to attach %s infrastructure %s: not in REAL_PROVISIONING_PROVIDERS", self.adapter.provider_id, infra.id)
        Environment.objects.filter(infrastructure_id=infra.id).update(
            status="ERROR", error_message=msg.BYO_DISABLED,
        )

    def _fail(self, env, error, logs) -> None:
        """A failed connection check is ERROR even after the cluster was once reachable: unlike a
        failed Terraform update, nothing keeps working when Launchpad cannot reach the cluster, and
        ACTIVE in the list would hide it. Reprovision (or Reconnect) retries from ERROR."""
        from api.services.terraform_worker import _capped_error, _capped_logs

        if env.first_activated_at is not None:
            logs = _capped_logs(env.logs, "\n[FAILED CHECK]\n", logs)
        else:
            logs = _capped_logs(logs)
        Environment.objects.filter(id=env.id).update(status="ERROR", logs=logs, error_message=_capped_error(error))
