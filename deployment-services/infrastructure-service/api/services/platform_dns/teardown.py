import logging
import time

from api.models.infrastructure import Infrastructure
from api.models.platform_dns_record import PlatformDnsRecord

from .legacy import platform_dns_enabled
from .producer import request_dns_reconcile

logger = logging.getLogger(__name__)

DEFAULT_TEARDOWN_TIMEOUT_SECONDS = 20
DEFAULT_TEARDOWN_POLL_INTERVAL_SECONDS = 1


class DnsTeardownPending(RuntimeError):
    pass


def request_and_await_dns_teardown(
    infrastructure_id,
    *,
    timeout_seconds: int = DEFAULT_TEARDOWN_TIMEOUT_SECONDS,
    poll_interval_seconds: int = DEFAULT_TEARDOWN_POLL_INTERVAL_SECONDS,
) -> None:
    infra_id = str(infrastructure_id)
    if not platform_dns_enabled():
        return

    infra = Infrastructure.objects.filter(id=infra_id).first()
    if infra is not None:
        infra.mark_dns_teardown_requested()

    request_dns_reconcile(infra_id, coalesce=False)

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        if not PlatformDnsRecord.objects.filter(infrastructure_id=infra_id).exists():
            logger.info("platform DNS teardown confirmed for %s", infra_id)
            return
        time.sleep(poll_interval_seconds)

    raise DnsTeardownPending(
        f"platform DNS teardown not confirmed for {infra_id} within {timeout_seconds}s"
    )


def has_live_dns_state(infrastructure_id) -> bool:
    infra_id = str(infrastructure_id)
    live = PlatformDnsRecord.objects.filter(infrastructure_id=infra_id).exists()
    if live and not platform_dns_enabled():
        logger.warning(
            "infra %s still has platform DNS ledger rows but platform DNS is off "
            "(LEGACY_PLATFORM_DNS_ENABLED); ignoring them (sweep_platform_dns removes zone orphans)",
            infra_id,
        )
        return False
    return live


_DELETE_CERT_RETRY_ATTEMPTS = 6
_DELETE_CERT_RETRY_INTERVAL_SECONDS = 10


def delete_acm_certificate_after_listener_removed(
    infrastructure_id, *, credentials: dict, region: str, infra_is_mock: bool = False, dev_mode: bool = False,
) -> None:
    import time

    from api.models.infrastructure_certificate import InfrastructureCertificate
    from api.services.cert_bootstrap import _acm_client

    cert = InfrastructureCertificate.objects.filter(infrastructure_id=infrastructure_id).first()
    if cert is None or not cert.cert_arn:
        return

    try:
        client = _acm_client(
            infra_is_mock=infra_is_mock, dev_mode=dev_mode, credentials=credentials, region=region,
        )
    except Exception:
        logger.exception(
            "ACM client construction failed for infra %s cert %s; certificate left in the "
            "customer's account", infrastructure_id, cert.cert_arn,
        )
        return

    from botocore.exceptions import ClientError

    for attempt in range(_DELETE_CERT_RETRY_ATTEMPTS):
        try:
            client.delete_certificate(CertificateArn=cert.cert_arn)
            logger.info("deleted ACM certificate %s for infra %s", cert.cert_arn, infrastructure_id)
            return
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            if code != "ResourceInUseException" or attempt + 1 >= _DELETE_CERT_RETRY_ATTEMPTS:
                logger.exception(
                    "ACM DeleteCertificate failed for infra %s cert %s after %d attempt(s): %s "
                    "(certificate left in the customer's account)",
                    infrastructure_id, cert.cert_arn, attempt + 1, code,
                )
                return
            logger.warning(
                "ACM DeleteCertificate for infra %s cert %s got ResourceInUse (attempt %d/%d); retrying",
                infrastructure_id, cert.cert_arn, attempt + 1, _DELETE_CERT_RETRY_ATTEMPTS,
            )
            time.sleep(_DELETE_CERT_RETRY_INTERVAL_SECONDS)
        except Exception:
            logger.exception(
                "ACM DeleteCertificate failed for infra %s cert %s (certificate left in the "
                "customer's account)", infrastructure_id, cert.cert_arn,
            )
            return
