import logging

from api.models.platform_dns_record import PlatformDnsRecord
from shared.enums.orchestrator import ComputeType

logger = logging.getLogger(__name__)


def is_dns_synced(infra_id) -> bool:
    rows = list(
        PlatformDnsRecord.objects.filter(
            infrastructure_id=infra_id,
            kind__in=[PlatformDnsRecord.KIND_EDGE, PlatformDnsRecord.KIND_WILDCARD],
        ).values_list("kind", "synced_at")
    )
    present_kinds = {kind for kind, _synced_at in rows}
    if present_kinds != {PlatformDnsRecord.KIND_EDGE, PlatformDnsRecord.KIND_WILDCARD}:
        return False
    return all(synced_at is not None for _kind, synced_at in rows)


def https_ready_for(infra, env) -> bool:
    if env is None:
        return False
    if infra.compute_type == ComputeType.EKS:
        return bool(env.eks_ingress_tls_ready)
    return bool(env.https_listener_arn)


def publish_host_readiness(infra_id) -> None:
    from api.messaging.producer.producer import infra_producer
    from api.models.environment import Environment
    from api.models.infrastructure import Infrastructure
    from api.models.infrastructure_certificate import InfrastructureCertificate
    from django.db import transaction

    try:
        with transaction.atomic():
            infra = Infrastructure.objects.select_for_update().filter(id=infra_id).first()
            if infra is None:
                return
            infra.host_readiness_version = infra.host_readiness_version + 1
            infra.save(update_fields=["host_readiness_version"])
            version = infra.host_readiness_version

        env = Environment.objects.filter(infrastructure_id=infra_id).first()
        cert = InfrastructureCertificate.objects.filter(infrastructure_id=infra_id).first()
        infra_producer.publish_host_readiness_updated(
            infra_id=infra_id,
            dns_label=infra.dns_label,
            tls_status=cert.tls_status if cert else None,
            dns_synced=is_dns_synced(infra_id),
            https_ready=https_ready_for(infra, env),
            version=version,
        )
    except Exception:
        logger.warning("publish_host_readiness failed for %s (non-fatal)", infra_id, exc_info=True)
