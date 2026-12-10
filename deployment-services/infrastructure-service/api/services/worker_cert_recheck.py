import logging
import os
import time
from datetime import timedelta

from django.utils import timezone

logger = logging.getLogger("api.management.commands.run_worker")

CERT_RECHECK_TIME_BUDGET_SECONDS = int(os.environ.get('INFRA_CERT_RECHECK_TIME_BUDGET_SECONDS', '20'))


def _cert_recheck_eligible(infra, env) -> bool:
    return (
        infra.dns_teardown_requested_at is None
        and infra.exited_at is None
        and env is not None and env.status == 'ACTIVE'
    )


def check_pending_certificates():
    from api.cloud_providers.aws.authenticate import assume_role_credentials_only
    from api.common.envs.application import app_config
    from api.models.environment import Environment
    from api.models.infrastructure_certificate import InfrastructureCertificate
    from api.services import cert_bootstrap
    from api.services.infra_queue import InfraQueue
    from django.utils import timezone
    from shared.mode import is_dev_mode

    dev_mode = is_dev_mode(app_config.mode)
    deadline = time.monotonic() + CERT_RECHECK_TIME_BUDGET_SECONDS

    pending = InfrastructureCertificate.objects.filter(
        tls_status=InfrastructureCertificate.TLS_PENDING,
    ).select_related("infrastructure")

    for cert in pending:
        if time.monotonic() > deadline:
            logger.warning("TLS PENDING re-check hit its time budget; remaining rows deferred to next tick")
            break

        infra = cert.infrastructure
        env = Environment.objects.filter(infrastructure_id=infra.id).first()
        if not _cert_recheck_eligible(infra, env):
            continue

        timed_out = (
            cert.tls_requested_at is not None
            and timezone.now() - cert.tls_requested_at > cert_bootstrap.ISSUED_CHECK_TIMEOUT
        )

        status = None
        if cert.cert_arn:
            try:
                credentials = assume_role_credentials_only(infra)
                region = (infra.metadata or {}).get("aws_region", "us-west-2")
                client = cert_bootstrap._acm_client(
                    infra_is_mock=infra.is_mock, dev_mode=dev_mode, credentials=credentials, region=region,
                )
                status = client.describe_certificate(CertificateArn=cert.cert_arn)["Certificate"]["Status"]
            except Exception:
                logger.warning(f"TLS ISSUED re-check failed for infra {infra.id} (will retry next tick)", exc_info=True)

        if status == "ISSUED":
            updated = InfrastructureCertificate.objects.filter(
                id=cert.id, tls_status=InfrastructureCertificate.TLS_PENDING,
            ).update(tls_status=InfrastructureCertificate.TLS_ISSUED)
            if updated:
                logger.info(f"TLS certificate ISSUED for infra {infra.id}; re-enqueuing provision to apply 443")
                InfraQueue.enqueue_provision(str(infra.id))
                _publish_host_readiness(infra.id)
        elif status in ("FAILED", "VALIDATION_TIMED_OUT", "REVOKED") or timed_out:
            InfrastructureCertificate.objects.filter(
                id=cert.id, tls_status=InfrastructureCertificate.TLS_PENDING,
            ).update(tls_status=InfrastructureCertificate.TLS_FAILED)
            if status in ("FAILED", "VALIDATION_TIMED_OUT", "REVOKED"):
                logger.warning(f"ACM reports {status} for infra {infra.id} certificate; marking FAILED")
            else:
                logger.warning(
                    f"TLS bootstrap timed out for infra {infra.id} after "
                    f"{cert_bootstrap.ISSUED_CHECK_TIMEOUT}; marking FAILED (env stays ACTIVE on path URL)"
                )
            _publish_host_readiness(infra.id)

    _reenqueue_issued_certs_missing_https_listener(deadline)
    _apply_eks_tls_for_issued_certs(deadline, dev_mode)


def _publish_host_readiness(infra_id) -> None:
    from api.services.host_readiness import publish_host_readiness
    publish_host_readiness(infra_id)


def _reenqueue_issued_certs_missing_https_listener(deadline):
    from api.models.environment import Environment
    from api.models.infrastructure_certificate import InfrastructureCertificate
    from api.services.infra_queue import InfraQueue
    from shared.enums.orchestrator import ComputeType

    issued = InfrastructureCertificate.objects.filter(
        tls_status=InfrastructureCertificate.TLS_ISSUED,
    ).select_related("infrastructure")

    for cert in issued:
        if time.monotonic() > deadline:
            logger.warning("TLS ISSUED re-enqueue sweep hit its time budget; remaining rows deferred to next tick")
            break

        infra = cert.infrastructure
        if infra.compute_type != ComputeType.ECS_FARGATE:
            continue

        env = Environment.objects.filter(infrastructure_id=infra.id).first()
        if not _cert_recheck_eligible(infra, env):
            continue
        if env.https_listener_arn:
            continue

        logger.info(f"TLS ISSUED for infra {infra.id} but https_listener_arn is unset; re-enqueuing provision")
        InfraQueue.enqueue_provision(str(infra.id))


EKS_TLS_PATCH_TIMEOUT = timedelta(minutes=30)


def _apply_eks_tls_for_issued_certs(deadline, dev_mode: bool):
    from api.cloud_providers.aws.authenticate import assume_role_credentials_only
    from api.models.environment import Environment
    from api.models.infrastructure_certificate import InfrastructureCertificate
    from api.services.eks_bootstrap import apply_eks_tls
    from api.services.host_readiness import publish_host_readiness
    from shared.enums.orchestrator import ComputeType

    issued = InfrastructureCertificate.objects.filter(
        tls_status=InfrastructureCertificate.TLS_ISSUED,
    ).select_related("infrastructure")

    for cert in issued:
        if time.monotonic() > deadline:
            logger.warning("EKS TLS patch sweep hit its time budget; remaining rows deferred to next tick")
            break

        infra = cert.infrastructure
        if infra.compute_type != ComputeType.EKS:
            continue

        env = Environment.objects.filter(infrastructure_id=infra.id).first()
        if not _cert_recheck_eligible(infra, env):
            continue
        if not env.cluster_arn or not cert.cert_arn:
            continue

        already_patched = env.eks_ingress_tls_ready and env.eks_ingress_tls_cert_arn == cert.cert_arn
        if already_patched:
            continue

        now = timezone.now()
        target_changed = env.eks_ingress_tls_cert_arn != cert.cert_arn
        if target_changed:
            Environment.objects.filter(id=env.id).update(
                eks_ingress_tls_ready=False, eks_ingress_tls_cert_arn=cert.cert_arn,
                eks_ingress_tls_patch_attempted_at=now,
            )
            env.eks_ingress_tls_cert_arn = cert.cert_arn
            env.eks_ingress_tls_patch_attempted_at = now
            publish_host_readiness(infra.id)
        elif (
            env.eks_ingress_tls_patch_attempted_at is not None
            and now - env.eks_ingress_tls_patch_attempted_at > EKS_TLS_PATCH_TIMEOUT
        ):
            logger.warning(
                f"EKS TLS patch for infra {infra.id} has been failing against cert "
                f"{cert.cert_arn} for over {EKS_TLS_PATCH_TIMEOUT}; giving up until the "
                "target certificate changes"
            )
            continue

        try:
            credentials = assume_role_credentials_only(infra)
            region = (infra.metadata or {}).get("aws_region", "us-west-2")
            cluster_name = env.cluster_arn.split("/")[-1]
            apply_eks_tls(
                infra, credentials=credentials, region=region, cluster_name=cluster_name,
                cert_arn=cert.cert_arn, infra_is_mock=infra.is_mock, dev_mode=dev_mode,
            )
        except Exception:
            logger.warning(f"EKS TLS patch failed for infra {infra.id} (will retry next tick)", exc_info=True)
            continue

        Environment.objects.filter(id=env.id).update(
            eks_ingress_tls_ready=True, eks_ingress_tls_patch_attempted_at=None,
        )
        logger.info(f"EKS IngressClassParams patched with TLS for infra {infra.id}")
        publish_host_readiness(infra.id)
